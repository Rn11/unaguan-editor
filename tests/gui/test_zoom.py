"""Bild-Zoom in der Oberfläche: Player-Zeile, Bereiche-Dialog, Tab Schneiden."""
from PySide6.QtCore import QPoint, Qt
from PySide6.QtWidgets import QInputDialog

from cs2clipper.core import zoom
from cs2clipper.core.zoom import Zoom, ZoomBook
from cs2clipper.gui import backend
from cs2clipper.gui.zoom_areas import ZoomAreasDialog, grab_frame
from cs2clipper.gui.zoom_preview import ZoomPreviewDialog
from tests.gui.test_feedback_090 import checked, load, run_cut, win  # noqa: F401

NOTES = """cs2_002:
0:02\t0:06\tchat eskaliert
0:07\t0:09\truhig
"""


def open_player(win, qtbot, video_dir, tmp_path):  # noqa: F811
    p = tmp_path / "zoom_notizen.txt"
    p.write_text(NOTES, encoding="utf-8")
    load(win, qtbot, video_dir, p, tmp_path)
    row = next(i for i, a in enumerate(win.assignments) if a.chosen and a.chosen.name == "cs2_002")
    win.open_in_player(row)
    return win.player


def test_player_sets_start_and_duration(win, qtbot, video_dir, tmp_path):  # noqa: F811
    pl = open_player(win, qtbot, video_dir, tmp_path)
    assert "[Zoom]" in pl.clip_list.item(0).text() and "[Zoom]" not in pl.clip_list.item(1).text()
    pl.select_row(0)
    assert pl.zoom_area.currentData() == "chat" and pl.zoom_duration.value() == 3 and pl.zoom_offset.value() == 0
    assert [(z.start, z.end, z.clip, z.nr) for z in pl.timeline.zooms] == [(2, 5, 0, 0)] and not pl.btn_zoom_auto.isEnabled()
    before = (tmp_path / "zoom_notizen.txt").read_text(encoding="utf-8")

    pl.zoom_duration.setValue(1.5)
    pl.seek(3.4)
    pl.btn_zoom_here.click()
    g = pl.group
    assert win.zoom_book.zooms(g, g.clips[0]) == [Zoom("chat", 3.4, 1.5)] == ZoomBook.load().zooms(g, g.clips[0])
    assert round(pl.zoom_offset.value(), 1) == 1.4 and pl.btn_zoom_auto.isEnabled()

    pl.seek(5)
    pl.btn_zoom_add.click()                     # zweiter Zoom an der aktuellen Stelle
    assert pl.zoom_sel.count() == 2 and pl.zoom_sel.currentIndex() == 1
    pl.zoom_area.setCurrentIndex(pl.zoom_area.findData("minimap"))
    pl._zoom_area_chosen(0)
    assert [z.area for z in win.zoom_book.zooms(g, g.clips[0])] == ["chat", "minimap"]
    pl.seek(8)                                  # außerhalb des Clips: nichts ändern
    pl.btn_zoom_here.click()
    assert win.zoom_book.zooms(g, g.clips[0])[1].start == 5 and "nicht im ausgewählten Clip" in pl.status.text()
    pl.zoom_area.setCurrentIndex(0)
    pl._zoom_area_chosen(0)                     # wieder entfernen
    assert len(win.zoom_book.zooms(g, g.clips[0])) == 1

    pl.select_row(1)                            # Clip ohne Stichwort
    assert pl.zoom_area.currentData() is None and not pl.zoom_duration.isEnabled()
    pl.seek(7.5)
    pl.zoom_area.setCurrentIndex(pl.zoom_area.findData("killfeed"))
    pl._zoom_area_chosen(0)
    assert win.zoom_book.zooms(g, g.clips[1]) == [Zoom("killfeed", 7.5, 3)]
    pl.btn_zoom_auto.click()
    assert win.zoom_book.zooms(g, g.clips[1]) == []
    assert (tmp_path / "zoom_notizen.txt").read_text(encoding="utf-8") == before     # Notizdatei unberührt


def test_custom_zoom_follows_edited_times_and_undo(win, qtbot, video_dir, tmp_path):  # noqa: F811
    pl = open_player(win, qtbot, video_dir, tmp_path)
    pl.set_edit_mode(True)
    pl.select_row(0)
    pl.zoom_duration.setValue(2)
    pl.nudge("start", -1)
    pl.nudge("end", 1)
    c = pl.group.clips[0]
    assert (c.start, c.end) == (1, 7) and win.zoom_book.zooms(pl.group, c) == [Zoom("chat", 2, 2)]
    win.undo_edit()
    assert win.zoom_book.zooms(pl.group, pl.group.clips[0]) == [Zoom("chat", 2, 2)]


def test_cut_tab_marks_changed_zoom(win, qtbot, video_dir, tmp_path, monkeypatch):  # noqa: F811
    pl = open_player(win, qtbot, video_dir, tmp_path)
    win.tabs.setCurrentIndex(4)
    assert "[Zoom: Chat]" in win.cut_table.item(0, 5).text()
    assert "2 neu" in run_cut(win, qtbot) and "mit Zoom: Chat ab 0:02" in win.log.toPlainText()
    assert win.cut_table.rowCount() == 0
    pl.select_row(0)
    pl.zoom_duration.setValue(1)
    assert win.cut_table.rowCount() == 1 and "Zoom geändert" in win.cut_table.item(0, 6).text()
    assert "Zoom jetzt anders" in win.plan_lbl.text() and checked(win) == []
    win.opt_zoom.setChecked(False)              # ohne Zoom schneiden: nichts vergleichen
    assert win.cut_table.rowCount() == 0 and win.cut_options().zooms is None
    win.opt_zoom.setChecked(True)
    win.changed_btn.click()
    assert len(checked(win)) == 1
    monkeypatch.setattr(win, "ask_recut", lambda n: "overwrite")
    run_cut(win, qtbot)
    win.cut_times = backend.CutTimes.load()
    win._update_plan()
    assert win.cut_table.rowCount() == 0


def test_areas_dialog(win, qtbot, video_dir, monkeypatch):  # noqa: F811
    img = grab_frame(video_dir / "cs2_002.mkv", 1)
    assert img is not None and grab_frame(video_dir / "fehlt.mkv", 1) is None
    dlg = ZoomAreasDialog(win.zoom_book, img, "killfeed")
    qtbot.addWidget(dlg)
    dlg.show()
    assert dlg.current().key == "killfeed" and not dlg.del_btn.isEnabled()
    f = dlg.view.frame()

    def pt(x, y):
        return QPoint(round(f.x() + x * f.width()), round(f.y() + y * f.height()))

    qtbot.mousePress(dlg.view, Qt.LeftButton, pos=pt(0.2, 0.4))      # außerhalb: neu zeichnen
    qtbot.mouseMove(dlg.view, pt(0.45, 0.65))
    qtbot.mouseRelease(dlg.view, Qt.LeftButton, pos=pt(0.45, 0.65))
    a = dlg.current()
    assert all(abs(v - w) < 0.01 for v, w in zip((a.x, a.y, a.w, a.h), (0.2, 0.4, 0.25, 0.25)))
    assert dlg.scale_lbl.text() in ("4,0-fach", "3,9-fach", "4,1-fach")
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: ("Punktestand", True))
    dlg.add_btn.click()
    assert dlg.current().words() == ["Punktestand"] and dlg.del_btn.isEnabled()
    dlg.duration.setValue(4.5)
    assert dlg.detect.isChecked()
    assert win.zoom_book.areas[1] == zoom.DEFAULT_AREAS[1]           # bis „Speichern“ nichts geändert
    dlg.apply_to(win.zoom_book)
    b = ZoomBook.load()
    assert b.duration == 4.5 and b.areas == win.zoom_book.areas and len(b.areas) == 5 and b.detect
    dlg.list.setCurrentRow(1)
    dlg.reset_btn.click()
    assert dlg.current() == zoom.DEFAULT_AREAS[1]


def test_drag_zoom_on_timeline(win, qtbot, video_dir, tmp_path):  # noqa: F811
    pl = open_player(win, qtbot, video_dir, tmp_path)
    tl, g = pl.timeline, pl.group
    before = [(c.start, c.end) for c in g.clips]
    pl.select_row(1)
    tl.zoom_to(2, 6, 1)

    def drag(t0, t1, dx=0):
        y = round(tl._zoom_rect(tl.zooms[0]).center().y())
        a, b = QPoint(round(tl.x_for(t0)) + dx, y), QPoint(round(tl.x_for(t1)) + dx, y)
        qtbot.mousePress(tl, Qt.LeftButton, pos=a)
        qtbot.mouseMove(tl, b)
        qtbot.mouseRelease(tl, Qt.LeftButton, pos=b)
        return win.zoom_book.zooms(g, g.clips[0])[0]

    z = drag(3.5, 4)                            # Mitte ziehen = verschieben, auch ohne Edit-Modus
    assert pl.clip_list.currentRow() == 0 and abs(z.start - 2.5) < 0.15 and z.duration == 3
    assert pl.zoom_offset.value() == round(z.start - 2, 1) and pl.btn_zoom_auto.isEnabled()
    z = drag(4, 9)                              # nicht über das Clip-Ende hinaus
    assert z == Zoom("chat", 3, 3)
    z = drag(3, 4, dx=2)                        # linkes Ende = Beginn, Ende bleibt
    assert abs(z.start - 4) < 0.15 and abs(z.start + z.duration - 6) < 0.01
    z = drag(6, 3, dx=-2)                       # Mindestlänge
    assert z.duration == 0.5
    assert not tl.grab().isNull() and [(c.start, c.end) for c in g.clips] == before
    assert ZoomBook.load().zooms(g, g.clips[0]) == [z]


def test_start_is_searched_in_background(win, qtbot, video_dir, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setattr(zoom.zoom_detect, "first_line", lambda *a: (True, 4.0))
    pl = open_player(win, qtbot, video_dir, tmp_path)
    pl.select_row(0)
    assert pl.zoom_offset.value() == 0 and "sucht" in pl.zoom_lbl.text()
    qtbot.waitUntil(lambda: pl.zoom_offset.value() == 1, timeout=10000)     # 3 s dauert er, der Clip endet bei 6
    assert "sucht" not in pl.zoom_lbl.text() and not pl.btn_zoom_auto.isEnabled()
    qtbot.waitUntil(lambda: win._zoom_search is None, timeout=5000)
    assert ZoomBook.load().zooms(pl.group, pl.group.clips[0]) == [Zoom("chat", 3, 3)]


def test_preview(win, qtbot, video_dir, tmp_path, monkeypatch):  # noqa: F811
    pl = open_player(win, qtbot, video_dir, tmp_path)
    pl.select_row(1)
    assert not pl.btn_zoom_preview.isEnabled()
    pl.select_row(0)
    seen = []

    def run(dlg):
        qtbot.waitUntil(lambda: dlg.error is not None, timeout=20000)
        if not dlg.error:       # der Player kommt mit dem Video aus dem Speicher zurecht
            qtbot.waitUntil(lambda: dlg.player.duration() > 3000, timeout=10000)
        seen.append((dlg.error, dlg.buffer.size() > 1000, dlg.info.text(), dlg.folder))
        dlg.reject()

    monkeypatch.setattr(ZoomPreviewDialog, "exec", run)
    pl.btn_zoom_preview.click()
    err, written, text, folder = seen[0]
    assert err == "" and written and "Chat, 3,0 s" in text and not folder.exists()
