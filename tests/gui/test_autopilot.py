"""Autopilot-Fenster: Vorschlag, Bearbeiten, Rückgängig, Vorschau, Sichern, Ausgabe."""
from pathlib import Path

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtWidgets import QFileDialog

from cs2clipper.core import episode_render, state
from cs2clipper.gui import folders
from cs2clipper.gui.film_strip import trimmed
from tests.gui.test_feedback_090 import load, win  # noqa: F401

NOTES = """cs2_002:
0:01\t0:04\tlustig "na toll"
0:05\t0:08\tchat ace
[0:09\t0:11]\tvielleicht
"""


def settled(ap) -> bool:
    return not ap.busy and not ap._preview_timer.isActive() and not ap._preview_stale and ap._seek_to is None


@pytest.fixture
def notes(tmp_path):
    p = tmp_path / "folge.txt"
    p.write_text(NOTES, encoding="utf-8")
    return p


@pytest.fixture
def ap(win, qtbot, video_dir, notes, tmp_path):  # noqa: F811
    load(win, qtbot, video_dir, notes, tmp_path)
    a = win.open_autopilot()
    qtbot.waitUntil(lambda: bool(a.ep.shots), timeout=30000)
    yield a
    a.close()
    qtbot.waitUntil(lambda: not a.busy, timeout=20000)


def clips(ap):
    return [s.label for s in ap.ep.shots if s.kind == "clip"]


def test_proposal_edit_undo_and_preview(ap, win, qtbot):  # noqa: F811
    assert clips(ap) == ['lustig "na toll"', "chat ace"] and [s.role for s in ap.ep.shots] == ["logo", "", "", "ende"]
    assert ap.unused_list.count() == 1 and "vielleicht" in ap.unused_list.item(0).text() and "Vorschlag" in ap.status.text()
    qtbot.waitUntil(lambda: settled(ap), timeout=60000)
    assert ap._preview_length == ap.ep.length and ap._preview_file.exists() and ap.strip.thumbs
    assert win.open_autopilot() is ap                       # zweiter Klick holt dasselbe Fenster

    s = ap.ep.shots[1]
    ap.select(s.uid)
    assert ap.text_table.rowCount() == 1 and ap.zoom_table.rowCount() == 0 and "Warum" in ap.why_lbl.text()
    before = ap.ep.to_json()
    ap.end_spin.setValue(s.end - 1)
    ap.gain_spin.setValue(3)
    ap.text_table.cellWidget(0, 0).setText("Na gut")
    ap.text_table.cellWidget(0, 0).editingFinished.emit()
    ap.text_table.cellWidget(0, 5).setValue(10)
    ap.seek(ap.ep.starts()[1] + 0.5)
    ap.add_zoom()
    s = ap.current()
    assert (s.gain, s.texts[0].text, s.texts[0].angle, len(s.zooms)) == (3, "Na gut", 10, 1)
    assert s.zooms[0].start == pytest.approx(s.start + 0.5, abs=0.05) and ap.zoom_table.rowCount() == 1
    for _ in range(5):
        ap.undo()
    assert ap.ep.to_json() == before and not ap.undo_btn.isEnabled()
    ap.redo()
    assert ap.ep.shots[1].end < before["shots"][1]["end"]
    qtbot.waitUntil(lambda: settled(ap), timeout=60000)
    assert ap._preview_length == ap.ep.length


def test_order_split_cards_and_unused(ap, qtbot):
    a, b = ap.ep.shots[1].uid, ap.ep.shots[2].uid
    ap.move_shot(b, 1)
    assert [s.uid for s in ap.ep.shots[1:3]] == [b, a]
    ap.seek(ap.ep.starts()[1] + 1)
    ap.split()
    assert len(ap.ep.shots) == 5 and ap.current() is ap.ep.shots[2]
    ap.seek(ap.ep.length - 5)
    ap.split()                                              # Karten lassen sich nicht teilen
    assert len(ap.ep.shots) == 5 and "nicht teilen" in ap.status.text()
    ap.add_card()
    card = ap.current()
    ap.end_spin.setValue(4)
    assert card.kind == "karte" and card.texts[0].duration == 4 and not ap.start_spin.isEnabled()
    ap.remove()
    ap.unused_list.setCurrentRow(0)
    ap.use_selected()
    assert not ap.ep.unused and ap.current().label == "vielleicht" and ap.ep.shots[-2] is ap.current()
    ap.remove()
    assert len(ap.ep.unused) == 1
    for s in list(ap.ep.shots):                             # alles weg: kein Absturz
        ap.select(s.uid)
        ap.remove()
    assert not ap.render_btn.isEnabled() and ap.ep.length == 0
    ap.toggle_play()
    ap.step(1)
    qtbot.waitUntil(lambda: not ap.busy and not ap._preview_timer.isActive(), timeout=30000)


def test_drag_on_the_timeline(ap, qtbot):
    st = ap.strip
    st.set_scale(40)
    y = 60

    def drag(x0, x1):
        qtbot.mousePress(st, Qt.LeftButton, pos=QPoint(round(x0), y))
        qtbot.mouseMove(st, QPoint(round(x1), y))
        qtbot.mouseRelease(st, Qt.LeftButton, pos=QPoint(round(x1), y))
    s = ap.ep.shots[2]
    old = s.start, s.end
    r = st.rect_of(2)
    drag(r.right() - 2, r.right() - 42)
    assert ap.ep.shots[2].uid == s.uid and ap.ep.shots[2].end == pytest.approx(old[1] - 1, abs=0.06)
    r = st.rect_of(2)
    drag(r.left() + 2, r.left() + 22)
    assert ap.ep.shots[2].start == pytest.approx(old[0] + 0.5, abs=0.06)
    r = st.rect_of(2)
    drag(r.center().x(), st.rect_of(1).left() + 4)          # vor die Szene davor ziehen
    assert ap.ep.shots[1].uid == s.uid and st.current == s.uid
    x = st.rect_of(3).center().x()
    drag(x, x + 2)                                          # nur ein Klick: auswählen und hinspringen
    assert st.position == pytest.approx((x + 2) / 40, abs=0.1) and ap.current() is ap.ep.shots[3]
    assert not st.grab().isNull()
    assert trimmed(s, "l", -100)[0] == 0 and trimmed(s, "r", 1000)[1] == pytest.approx(s.limit, abs=0.01)


def test_state_is_kept_and_new_notes_show_up(win, qtbot, video_dir, notes, tmp_path):  # noqa: F811
    load(win, qtbot, video_dir, notes, tmp_path)
    a = win.open_autopilot()
    qtbot.waitUntil(lambda: bool(a.ep.shots), timeout=30000)
    a.select(a.ep.shots[1].uid)
    a.gray_chk.setChecked(True)
    saved = a.ep.to_json()
    folder = a.renderer.folder
    a.close()
    qtbot.waitUntil(lambda: not a.busy, timeout=20000)
    assert not folder.exists() and len(list(state.state_dir().glob("folge_*.json"))) == 1

    notes.write_text(NOTES + "0:04\t0:05\tganz neu\n", encoding="utf-8")
    win.parse_and_assign()
    b = win.open_autopilot()
    assert b is not a and b.ep.to_json() == saved
    qtbot.waitUntil(lambda: len(b.ep.unused) == 2, timeout=30000)
    assert "letzter Stand" in b.status.text() and "Neu in den Notizen: 1" in b.status.text()
    assert "neu in den Notizen" in b.unused_list.item(0).text()
    b.set_checks["maybe"].setChecked(True)
    b.plan_btn.click()
    qtbot.waitUntil(lambda: "ganz neu" in clips(b), timeout=30000)
    assert "vielleicht" in clips(b)
    b.undo()                                                # auch „Neu planen“ lässt sich zurücknehmen
    assert "ganz neu" not in clips(b)
    b.close()
    qtbot.waitUntil(lambda: not b.busy, timeout=20000)


def test_outputs(ap, qtbot, tmp_path, monkeypatch):
    end = ap.ep.shots[-1]
    ap.select(end.uid)
    ap.end_spin.setValue(1)
    out = tmp_path / "fertig" / "Folge 1.mp4"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **k: (str(out), ""))
    ap.render_btn.click()
    assert not ap.render_btn.isEnabled()
    qtbot.waitUntil(lambda: "ausgabe" not in ap._workers, timeout=60000)
    assert out.exists() and "Fertig" in ap.status.text(), ap.status.text()
    assert folders.last_prompt[0] == "Folge fertig" and [p.name for p in out.parent.iterdir()] == [out.name]
    assert episode_render.video_props(out, "ffprobe").duration == pytest.approx(ap.ep.length, abs=0.1)

    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *a, **k: str(tmp_path))
    ap.vegas_btn.click()
    qtbot.waitUntil(lambda: "ausgabe" not in ap._workers, timeout=60000)
    folder = next(tmp_path.glob("*_VEGAS"))
    assert (folder / "Folge_einfuegen.cs").exists() and list(folder.glob("bilder/*.png"))

    ap.ep.shots[1].source = str(Path(tmp_path) / "weg.mkv")
    ap.render_btn.click()
    qtbot.waitUntil(lambda: "ausgabe" not in ap._workers, timeout=60000)
    assert "weg.mkv nicht gefunden" in ap.status.text() and out.exists()


def test_without_clips_and_closing_while_planning(win, qtbot, video_dir, notes, tmp_path):  # noqa: F811
    assert win.open_autopilot() is None and "Noch keine Clips" in win.statusBar().currentMessage()
    load(win, qtbot, video_dir, notes, tmp_path)
    win.open_autopilot()
    win.close()
    qtbot.waitUntil(lambda: not win.hanging_threads(), timeout=20000)
