import json
from pathlib import Path

import pytest

pytest.importorskip("PySide6")
pytest.importorskip("pytestqt")

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtWidgets import QMessageBox  # noqa: E402

from discowars import model as M  # noqa: E402
from discowars.gui import app as gui_app  # noqa: E402
from discowars.gui.main_window import MainWindow  # noqa: E402
from discowars.model import Event  # noqa: E402

DATA = Path(__file__).parent / "data"
CSV = DATA / "wertungen.csv"


@pytest.fixture
def win(qtbot, monkeypatch):
    w = MainWindow()
    monkeypatch.setattr(w, "_ask_save", lambda: QMessageBox.StandardButton.Discard)
    monkeypatch.setattr(w, "info_box", lambda *a, **k: None)
    qtbot.addWidget(w)
    w.resize(1600, 900)
    w.show()
    qtbot.waitExposed(w)
    yield w
    for r in list(w._runners):
        r.thread.cancel()
        r.thread.wait(10000)


def key(qtbot, w, k, mod=Qt.KeyboardModifier.NoModifier):
    qtbot.keyClick(w.preview, k, mod)


def test_window_starts_with_title(win):
    assert win.windowTitle().startswith("DiscoWars Overlay-Editor ")
    assert win.project.events == []


def test_main_opens_csv(qtbot):
    w = gui_app.create_window([str(CSV)])
    qtbot.addWidget(w)
    assert len(w.project.events) == 31
    assert w.model.rowCount() == 31
    assert w.dirty  # CSV-Import -> noch nicht als Projekt gespeichert
    assert w.check_list.count() >= 1
    w.dirty = False


def test_keyboard_capture(qtbot, win):
    win.seek(10)
    key(qtbot, win, Qt.Key.Key_N)
    win.seek(20)
    key(qtbot, win, Qt.Key.Key_Q)
    key(qtbot, win, Qt.Key.Key_7)
    win.seek(22)
    key(qtbot, win, Qt.Key.Key_P)
    key(qtbot, win, Qt.Key.Key_5)
    win.seek(30)
    key(qtbot, win, Qt.Key.Key_N)
    win.seek(35)
    key(qtbot, win, Qt.Key.Key_P)
    key(qtbot, win, Qt.Key.Key_0)
    win.seek(50)
    key(qtbot, win, Qt.Key.Key_E)
    win.ask_reveal = lambda n: (n, "Aldi")
    win.seek(55)
    key(qtbot, win, Qt.Key.Key_A)
    win.seek(57)
    key(qtbot, win, Qt.Key.Key_A)
    win.seek(60)
    key(qtbot, win, Qt.Key.Key_T)
    got = [(e.t, e.kind, e.product, e.person, e.points, e.text) for e in win.project.events]
    assert got == [
        (10.0, "test", 1, None, None, ""),
        (20.0, "punkte", 1, "A", 7, ""),
        (22.0, "punkte", 1, "B", 5, ""),
        (30.0, "test", 2, None, None, ""),
        (35.0, "punkte", 2, "B", 10, ""),
        (50.0, "ende", None, None, None, ""),
        (55.0, "aufloesung", 1, None, None, "Aldi"),
        (57.0, "aufloesung", 2, None, None, "Aldi"),
        (60.0, "tabelle", None, None, None, ""),
    ]
    assert win.windowTitle().endswith("*")


def test_half_points_and_digit_without_person(qtbot, win):
    win.project.events.append(Event(0.0, "test", product=1))
    win.project_changed()
    win.seek(5)
    key(qtbot, win, Qt.Key.Key_7)          # ohne Q/P: nichts
    assert len(win.project.events) == 1
    key(qtbot, win, Qt.Key.Key_Q)
    key(qtbot, win, Qt.Key.Key_7)
    key(qtbot, win, Qt.Key.Key_Plus)       # 7 -> 7,5
    key(qtbot, win, Qt.Key.Key_P)
    key(qtbot, win, Qt.Key.Key_6, Qt.KeyboardModifier.ShiftModifier)
    pts = [(e.person, e.points) for e in win.project.events if e.kind == "punkte"]
    assert pts == [("A", 7.5), ("B", 6.5)]


def test_transport_keys(qtbot, win):
    win.seek(20)
    key(qtbot, win, Qt.Key.Key_Right)
    assert win.position() == pytest.approx(25)
    key(qtbot, win, Qt.Key.Key_Left, Qt.KeyboardModifier.ShiftModifier)
    assert win.position() == pytest.approx(24)
    key(qtbot, win, Qt.Key.Key_Period)
    assert win.position() == pytest.approx(24 + 1001 / 60000, abs=1e-3)
    key(qtbot, win, Qt.Key.Key_Space)
    assert win.transport.is_playing()
    key(qtbot, win, Qt.Key.Key_Space)
    assert not win.transport.is_playing()


def test_undo_redo_and_delete(qtbot, win):
    win.seek(3)
    key(qtbot, win, Qt.Key.Key_N)
    win.seek(8)
    key(qtbot, win, Qt.Key.Key_N)
    assert [e.product for e in win.project.events] == [1, 2]
    win.tabs.setCurrentWidget(win.ev_tab)
    key(qtbot, win, Qt.Key.Key_Delete)     # neues Ereignis ist markiert
    assert [e.product for e in win.project.events] == [1]
    qtbot.keyClick(win.preview, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
    assert [e.product for e in win.project.events] == [1, 2]
    win.undo()
    win.undo()
    assert win.project.events == []
    win.redo()
    assert [e.product for e in win.project.events] == [1]


def test_table_editing_keeps_sorted(win):
    win.project.events[:] = [Event(1.0, "test", product=1), Event(5.0, "punkte", product=1, person="A", points=6)]
    win.project_changed()
    m = win.model
    assert m.data(m.index(1, 4)) == "6"
    assert m.setData(m.index(1, 0), "0:00,50")
    assert [e.kind for e in win.project.events] == ["punkte", "test"]
    assert m.setData(m.index(0, 4), 7.5)
    assert win.project.events[0].points == 7.5
    assert m.setData(m.index(0, 3), "B")
    assert m.data(m.index(0, 3)) == "Lars"
    assert not m.setData(m.index(0, 0), "quatsch")
    win.undo()
    assert win.project.events[0].person == "A"


def test_style_change_renders_preview(qtbot, win):
    win.open_path(str(CSV))
    win.seek(312)
    for i in range(win.settings.style_combo.count()):
        win.settings.style_combo.setCurrentIndex(i)
        win.render_overlay()
        assert win.preview.overlay_image is not None
        assert win.preview.overlay_image.width() == 1920
        assert "Vorschau-Fehler" not in win.statusBar().currentMessage()
    assert win.project.style == win.settings.style_combo.currentData()
    # Stil-Option ändern -> Projekt + Vorschau
    w = win.settings.opt_widgets["skala"]
    w.setValue(1.5)
    assert win.project.style_options["skala"] == 1.5
    win.render_overlay()
    img = win.preview.grab()
    assert not img.isNull()
    win.dirty = False


def test_settings_persons(win):
    s = win.settings
    s.add_person_btn.click()
    assert [p.key for p in win.project.persons] == ["A", "B", "C"]
    s._remove_person(2)
    assert len(win.project.persons) == 2
    s._remove_person(0)           # mindestens zwei bleiben
    assert len(win.project.persons) == 2


def test_save_load_roundtrip(qtbot, win, tmp_path):
    win.open_path(str(CSV))
    win.project.title = "TEST"
    dst = tmp_path / "x.punkte.json"
    assert win.save_to(str(dst))
    assert not win.dirty and not win.windowTitle().endswith("*")
    data = json.loads(dst.read_text(encoding="utf-8"))
    assert data["format"] == "discowars-punkte"
    w2 = MainWindow()
    qtbot.addWidget(w2)
    assert w2.open_path(str(dst))
    assert w2.project.to_dict() == win.project.to_dict()
    assert str(dst.resolve()) in w2.recent


def test_autosave(win):
    win.seek(2)
    win.capture_test()
    p = win.autosave()
    assert p is not None and p.exists()
    assert M.load_project(p).events[0].kind == "test"


def test_export_package_worker(qtbot, win, tmp_path):
    win.open_path(str(CSV))
    out = tmp_path / "paket"
    runner = win.start_package_export(str(out), start=29.0, end=31.0, notify=False, show_dialog=False)
    qtbot.waitUntil(lambda: runner.done, timeout=30000)
    assert runner.error is None, runner.error
    assert (out / "platzierung.csv").exists()
    assert (out / "Overlays_einfuegen.cs").exists()
    win.dirty = False


def test_export_cancel(qtbot, win, tmp_path):
    win.open_path(str(CSV))
    runner = win.start_package_export(str(tmp_path / "p2"), notify=False, show_dialog=False)
    runner.thread.cancel()
    qtbot.waitUntil(lambda: runner.done, timeout=30000)
    assert runner.was_cancelled or runner.result is not None
    assert runner.error is None
    win.dirty = False


def test_suggestion_dialog_from_transcript(qtbot, win, monkeypatch):
    segs = win.import_transcript(str(DATA / "blindtest_auszug.json"), show=False)
    assert segs
    from discowars.transcript import suggest_events
    dlg = win.make_suggestion_dialog(suggest_events(segs, win.project), segs)
    qtbot.addWidget(dlg)
    assert dlg.table.rowCount() > 0
    sel = dlg.selected_events()
    assert sel and all(isinstance(e, Event) for e in sel)
    assert dlg.replace_mode()
    win.apply_events(sel, replace=True)
    assert len(win.project.events) == len(sel)


def test_ai_bridge_in_gui(qtbot, win, monkeypatch):
    text = win.copy_ai_prompt()
    from PySide6.QtWidgets import QApplication
    assert QApplication.clipboard().text() == text
    shown = {}
    monkeypatch.setattr(win, "show_suggestions", lambda s, seg, title, meta=None, transcript=None: shown.update(s=s, meta=meta))
    from discowars.gui import main_window as MW
    monkeypatch.setattr(MW.AiReplyDialog, "exec", lambda self: MW.AiReplyDialog.DialogCode.Accepted)
    win.paste_ai_reply('```json\n{"events": [{"t": "0:05", "kind": "test", "product": 1}]}\n```')
    assert [s.event.kind for s in shown["s"]] == ["test"]
    assert shown["s"][0].confidence is None
    assert shown["meta"] == {}


def test_check_list_click_seeks(win):
    win.project.events[:] = [Event(65.0, "punkte", product=99, person="A", points=5)]
    win.project_changed()
    win.update_checks()
    items = [win.check_list.item(i) for i in range(win.check_list.count())]
    timed = [it for it in items if it.data(Qt.ItemDataRole.UserRole) is not None]
    assert timed
    win._check_clicked(timed[0])
    assert win.position() == pytest.approx(64.0)


def test_editing_cell_does_not_capture(qtbot, win):
    win.project.events[:] = [Event(1.0, "test", product=1, quote="x")]
    win.project_changed()
    idx = win.model.index(0, 6)
    win.table.setCurrentIndex(idx)
    win.table.edit(idx)
    editor = win.table.focusWidget() if win.table.state() == win.table.State.EditingState else None
    if editor is None:
        pytest.skip("Editor ließ sich offscreen nicht öffnen")
    qtbot.keyClick(editor, Qt.Key.Key_N)
    assert len(win.project.events) == 1
