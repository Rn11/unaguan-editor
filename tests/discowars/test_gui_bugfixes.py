"""Regressionstests zu gefundenen Fehlern der Oberfläche."""
import pytest

pytest.importorskip("PySide6")
pytest.importorskip("pytestqt")

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtWidgets import QMessageBox  # noqa: E402

from discowars import model as M  # noqa: E402
from discowars import vorgabe as V  # noqa: E402
from discowars.gui import util as U  # noqa: E402
from discowars.gui.dialogs import VideoExportDialog  # noqa: E402
from discowars.gui.events_table import C_NR, C_PERSON, C_POINTS, C_TIME  # noqa: E402
from discowars.gui.main_window import MainWindow  # noqa: E402
from discowars.model import Event, Project  # noqa: E402

NONE = Qt.KeyboardModifier.NoModifier


@pytest.fixture
def win(qtbot, monkeypatch):
    p = Project(product_count=3, events=[
        Event(1.234, "test", product=1), Event(5.0, "punkte", product=1, person="A", points=7),
        Event(8.0, "punkte", product=1, person="B", points=6), Event(20.0, "test", product=2)])
    w = MainWindow(p)
    monkeypatch.setattr(w, "_ask_save", lambda: QMessageBox.StandardButton.Discard)
    qtbot.addWidget(w)
    w.resize(1400, 900)
    w.show()
    qtbot.waitExposed(w)
    return w


def test_delete_key_only_with_visible_table(win):
    win.tabs.setCurrentWidget(win.ai_panel)
    win.table.selectRow(0)
    win.handle_key(Qt.Key.Key_Delete, NONE)
    assert len(win.project.events) == 4         # Tabelle nicht zu sehen -> nichts gelöscht
    win.tabs.setCurrentWidget(win.ev_tab)
    win.table.selectRow(0)
    win.handle_key(Qt.Key.Key_Delete, NONE)
    assert len(win.project.events) == 3


def test_undo_keeps_transcript_and_ai_settings(win):
    win.add_event(Event(30.0, "ende"))
    win.project.transcript = [{"start": 0.0, "end": 1.0, "text": "Hallo", "speaker": ""}]
    win.project.ai = {"context": "Folge Eis"}
    win.undo()
    assert len(win.project.events) == 4
    assert win.project.transcript and win.project.ai == {"context": "Folge Eis"}
    win.redo()
    assert len(win.project.events) == 5 and win.project.transcript


def test_failed_change_adds_no_undo_step(win):
    with pytest.raises(ZeroDivisionError):
        win.modify("x", lambda: 1 / 0)
    assert win._undo == []


def test_undo_restores_settings_widgets(win):
    win.modify("Titel ändern", lambda: setattr(win.project, "title", "NEU"))
    win.settings.load()
    win.undo()
    assert win.settings.title_edit.text() == "WERTUNG"


def edit_cell(win, row, col, change=None):
    idx = win.model.index(row, col)
    d = win.table.itemDelegate()
    ed = d.createEditor(win.table, None, idx)
    d.setEditorData(ed, idx)
    if change:
        change(ed)
    d.setModelData(ed, win.model, idx)
    ed.deleteLater()


def test_confirming_a_cell_without_change_keeps_the_value(win):
    ev = win.project.events
    ev[1].points = 7.25
    ev[2].person = "Z"
    ev[3].product = 150
    for r, c in ((0, C_TIME), (1, C_POINTS), (2, C_PERSON), (3, C_NR)):
        edit_cell(win, r, c)
    assert (ev[0].t, ev[1].points, ev[2].person, ev[3].product) == (1.234, 7.25, "Z", 150)
    assert not win.dirty
    edit_cell(win, 1, C_POINTS, lambda e: e.setValue(8.5))
    assert ev[1].points == 8.5


def test_time_beyond_limit_is_rejected(win, tmp_path):
    msgs = []
    win.model.error_handler = msgs.append
    assert not win.model.setData(win.model.index(0, C_TIME), "9999999")
    assert msgs and win.project.events[0].t == 1.234
    win.shift_times(9e9)
    assert win.save_to(str(tmp_path / "a.punkte.json"))
    M.load_project(tmp_path / "a.punkte.json")


def test_negative_times_are_visible(win):
    win.shift_times(-5)
    assert win.model.data(win.model.index(0, C_TIME)) == "−0:03,77"


def show_text(win):
    win.tabs.setCurrentWidget(win.text_panel)
    return win.text_panel.edit


def test_save_takes_over_text_typed_just_before(win, tmp_path):
    ed = show_text(win)
    ed.setPlainText(ed.toPlainText() + "0:40,00 ende\n")
    path = tmp_path / "a.punkte.json"
    assert win.save_to(str(path))
    assert M.load_project(path).events[-1].kind == "ende"
    assert not win.dirty


def test_close_notices_text_typed_just_before(win):
    ed = show_text(win)
    ed.setPlainText(ed.toPlainText() + "0:40,00 ende\n")
    asked = []
    win._ask_save = lambda: asked.append(1) or QMessageBox.StandardButton.Cancel
    assert not win.maybe_save()
    assert asked


def test_save_takes_over_focused_settings_field(win, tmp_path, monkeypatch):
    win.tabs.setCurrentWidget(win.settings)
    e = win.settings.title_edit
    e.setText("NEUER TITEL")
    e.setModified(True)
    monkeypatch.setattr(win, "focusWidget", lambda: e)
    path = tmp_path / "a.punkte.json"
    assert win.save_to(str(path))
    assert M.load_project(path).title == "NEUER TITEL"


def test_save_takes_over_ai_context(win, tmp_path):
    win.tabs.setCurrentWidget(win.ai_panel)
    win.ai_panel.context.setPlainText("Folge Eiskaffee")
    path = tmp_path / "a.punkte.json"
    assert win.save_to(str(path))
    assert M.load_project(path).ai["context"] == "Folge Eiskaffee"


def test_live_text_does_not_wipe_events_captured_meanwhile(win):
    ed = show_text(win)
    good = ed.toPlainText()
    ed.setPlainText(good + "0:40,00 quatsch\n")          # Fehler: wird nicht übernommen
    win.text_panel.flush()
    win.add_event(Event(33.0, "test", product=3))          # inzwischen per Tastatur erfasst
    ed.setPlainText(good + "0:40,00 ende\n")
    win.text_panel.flush()
    assert any(e.t == 33.0 for e in win.project.events)
    assert win.text_panel.apply_now()                      # ausdrücklich übernehmen geht weiterhin
    assert not any(e.t == 33.0 for e in win.project.events)


def test_text_tab_is_current_when_opened(win):
    win.tabs.setCurrentWidget(win.ev_tab)
    win.add_event(Event(33.0, "ende"))
    win.undo()
    win.add_event(Event(34.0, "ende"))
    assert show_text(win).toPlainText() == V.to_text(win.project)


def test_custom_size_and_rate_are_listed_once(win):
    win.project.width, win.project.fps = 1000, 48.0
    n = []
    for _ in range(3):
        win.settings.load()
        n.append((win.settings.res_combo.count(), win.settings.fps_combo.count()))
    assert len(set(n)) == 1
    assert win.settings.res_combo.currentText().startswith("1000")


def test_infinite_position_is_rejected(win):
    win.settings.load()
    e = win.settings.opt_widgets["tabelle_x"]
    e.setText("inf")
    e.editingFinished.emit()
    assert "tabelle_x" not in win.project.style_options


def test_missing_suffix_asks_before_overwriting(win, tmp_path, monkeypatch):
    (tmp_path / "a.punkte.json").write_text("alt")
    answer = [QMessageBox.StandardButton.No]
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: answer[0])
    assert win._with_suffix(str(tmp_path / "a"), ".punkte.json", ".json") is None
    assert win._with_suffix(str(tmp_path / "b"), ".punkte.json", ".json").endswith("b.punkte.json")
    answer[0] = QMessageBox.StandardButton.Yes
    assert win._with_suffix(str(tmp_path / "a"), ".punkte.json", ".json")


def test_utf16_project_is_recognized(tmp_path):
    p = tmp_path / "x.json"
    p.write_text('{"format": "discowars-punkte", "title": "Käse"}', encoding="utf-16")
    assert U.is_project_json(str(p))
    p.write_bytes(b"\xff\xfe\x00")
    assert not U.is_project_json(str(p))


def test_video_dialog_adds_suffix(qtbot, tmp_path):
    d = VideoExportDialog(str(tmp_path / "kontrolle"), 0, 1)
    qtbot.addWidget(d)
    assert d.values()[0].endswith("kontrolle.mp4")


def _prepared(tmp_path):
    from discowars import updates
    work = tmp_path / "arbeit"
    work.mkdir()
    return updates.Prepared("setup", "9.9.9", tmp_path, work / "s.exe", work)


def test_update_asks_for_edits_made_during_download(win, tmp_path, monkeypatch):
    """Während des Downloads geänderte Projekte gingen beim Neustart still verloren."""
    launched = []
    win._launch_update = launched.append
    win.dirty = True
    monkeypatch.setattr(win, "_ask_save", lambda: QMessageBox.StandardButton.Cancel)
    p = _prepared(tmp_path)
    win._update_prepared(p, "")
    assert not launched and win.isVisible() and not p.work_dir.exists()


def test_update_after_discard_asks_once_and_keeps_backup(win, tmp_path, monkeypatch):
    asked, launched = [], []
    win._launch_update = launched.append
    win.dirty = True
    monkeypatch.setattr(win, "_ask_save", lambda: asked.append(1) or QMessageBox.StandardButton.Discard)
    discarded = []
    monkeypatch.setattr(win.backups, "discarded", lambda: discarded.append(1))
    win._update_prepared(_prepared(tmp_path), "")
    assert launched and len(asked) == 1 and not win.isVisible() and discarded
