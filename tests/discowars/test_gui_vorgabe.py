"""GUI: Text-Editor, Zeitleiste verschieben, KI-Auftrag und KI-Vorgabe mit Projektangaben."""
from pathlib import Path

import pytest

pytest.importorskip("PySide6")
pytest.importorskip("pytestqt")

from PySide6.QtCore import QPoint, Qt  # noqa: E402
from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402

from discowars.gui.main_window import MainWindow  # noqa: E402
from discowars.model import Event, import_csv  # noqa: E402

CSV = Path(__file__).parent / "data" / "wertungen.csv"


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
    w.dirty = False


def _set_text(panel, text):
    panel.edit.setPlainText(text)


def test_text_editor_shows_project_and_follows_changes(win):
    win.project.events[:] = import_csv(CSV)
    win.project_changed()
    text = win.text_panel.edit.toPlainText()
    assert "personen: A=Sven, B=Lars" in text and "punkte    2 Lars 6" in text
    win.add_event(Event(500.0, "tabelle"))
    assert "8:20,00 endstand" in win.text_panel.edit.toPlainText()


def test_text_editor_live_apply_with_undo(qtbot, win):
    panel = win.text_panel
    _set_text(panel, "titel: PROBE\nprodukte: 2\n\n0:05 test 1\n0:20 punkte 1 Sven 7\n0:25 punkte 1 Lars 6,5\n")
    qtbot.waitUntil(lambda: len(win.project.events) == 3, timeout=3000)
    assert win.project.title == "PROBE" and win.project.product_count == 2
    assert win.settings is not None
    assert [(e.person, e.points) for e in win.project.events[1:]] == [("A", 7), ("B", 6.5)]
    # Tippen wird zusammengefasst und überschreibt den getippten Text nicht
    assert panel.edit.toPlainText().startswith("titel: PROBE")
    win.undo()
    assert win.project.events == [] and win.project.title != "PROBE"
    assert "PROBE" not in panel.edit.toPlainText()


def test_text_editor_errors_keep_project(qtbot, win):
    win.project.events[:] = [Event(1.0, "test", product=1)]
    win.project_changed()
    panel = win.text_panel
    _set_text(panel, "0:01 test 1\n0:05 punkte 1 Sven\n")
    qtbot.wait(900)
    assert win.project.events == [Event(1.0, "test", product=1)]
    assert panel.errors.count() == 1 and "Zeile 2" in panel.errors.item(0).text()
    assert "Fehler" in panel.status.text()
    # Fremde Änderung ersetzt den kaputten Text nicht
    win.add_event(Event(9.0, "ende"))
    assert "punkte 1 Sven\n" in panel.edit.toPlainText()
    panel.reload(force=True)
    assert panel.errors.count() == 0 and "ende" in panel.edit.toPlainText()


def test_text_editor_manual_mode_and_insert_time(qtbot, win):
    panel = win.text_panel
    panel.live_cb.setChecked(False)
    _set_text(panel, "")
    win.seek(12.34)
    panel.insert_time()
    panel.edit.insertPlainText("test 1")
    assert panel.edit.toPlainText().startswith("0:12,34  test 1")
    qtbot.wait(900)
    assert win.project.events == []          # ohne Live nichts übernommen
    assert panel.apply_now()
    assert win.project.events == [Event(12.34, "test", product=1)]
    # Strg+T auf einer Zeile mit Zeit ersetzt die Zeit
    win.seek(20.0)
    panel.insert_time()
    assert panel.edit.toPlainText().startswith("0:20,00  test 1")


def test_text_editor_double_click_seeks(win):
    win.project.events[:] = [Event(65.0, "test", product=1)]
    win.project_changed()
    panel = win.text_panel
    line = next(i + 1 for i, ln in enumerate(panel.edit.toPlainText().splitlines()) if "test" in ln
                and ln.strip()[0].isdigit())
    panel._line_activated(line)
    assert win.position() == pytest.approx(64.0)


def test_timeline_drag_moves_event(qtbot, win):
    ev = Event(30.0, "test", product=1)
    win.project.events[:] = [ev]
    win.project_changed()
    tl = win.timeline
    tl.set_duration(100.0)
    x0 = int(round(tl._x(30.0)))
    x1 = int(round(tl._x(50.0)))
    qtbot.mousePress(tl, Qt.MouseButton.LeftButton, pos=QPoint(x0, 40))
    qtbot.mouseMove(tl, QPoint(x0 + 10, 40))
    qtbot.mouseMove(tl, QPoint(x1, 40))
    qtbot.mouseRelease(tl, Qt.MouseButton.LeftButton, pos=QPoint(x1, 40))
    assert win.project.events[0].t == pytest.approx(50.0, abs=0.5)
    win.undo()
    assert win.project.events[0].t == 30.0
    x0 = int(round(tl._x(30.0)))             # Dauer kann sich durch das Rückgängig geändert haben
    # Klick ohne Ziehen springt nur zur Marke
    qtbot.mouseClick(tl, Qt.MouseButton.LeftButton, pos=QPoint(x0 + 2, 40))
    assert win.project.events[0].t == 30.0 and win.position() == pytest.approx(30.0)
    # Umschalt = nur springen
    qtbot.mouseClick(tl, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.ShiftModifier, QPoint(x0 + 4, 40))
    assert win.position() != pytest.approx(30.0, abs=0.01)


def test_ai_prompt_dialog_remembers_options(qtbot, win, monkeypatch):
    from discowars.gui import main_window as MW
    win.project.events[:] = [Event(5.0, "test", product=1)]
    win.project_changed()

    def fake_exec(dlg):
        dlg.source.setCurrentIndex(dlg.source.findData("video"))
        dlg.fmt.setCurrentIndex(dlg.fmt.findData("text"))
        dlg.include.setChecked(True)
        dlg.context.setPlainText("Folge Eiskaffee")
        assert "Video" in dlg.note.text()
        assert "Folge Eiskaffee" in dlg.preview.toPlainText()
        return MW.AiPromptDialog.DialogCode.Accepted
    monkeypatch.setattr(MW.AiPromptDialog, "exec", fake_exec)
    win.ai_prompt_dialog()
    clip = QApplication.clipboard().text()
    assert "angehängte Video" in clip and "Folge Eiskaffee" in clip and "Bisherige Ereignisliste" in clip
    assert win.project.ai == {"source": "video", "format": "text", "include_events": True,
                              "context": "Folge Eiskaffee"}
    assert win.copy_ai_prompt() == clip


def test_paste_ai_reply_applies_meta_and_events(qtbot, win, monkeypatch):
    from discowars.gui import main_window as MW
    monkeypatch.setattr(MW.AiReplyDialog, "exec", lambda self: MW.AiReplyDialog.DialogCode.Accepted)
    seen = {}

    def fake_exec(dlg):
        seen["rows"] = dlg.table.rowCount()
        seen["meta"] = sorted(dlg.meta_checks)
        seen["unchecked"] = [r for r in range(dlg.table.rowCount())
                             if dlg.table.item(r, 0).checkState() != Qt.CheckState.Checked]
        return MW.SuggestionDialog.DialogCode.Accepted
    monkeypatch.setattr(MW.SuggestionDialog, "exec", fake_exec)
    reply = ("<discowars><projekt titel='FINALE' produkte='3'/>"
             "<ereignis t='0:05' typ='test' nr='1' sicherheit='0.95'/>"
             "<ereignis t='0:09' typ='punkte' nr='1' person='Sven' punkte='4' sicherheit='0.3'/></discowars>")
    win.paste_ai_reply(reply)
    assert seen == {"rows": 2, "meta": ["product_count", "title"], "unchecked": [1]}
    assert win.project.title == "FINALE" and win.project.product_count == 3
    assert [e.kind for e in win.project.events] == ["test"]
    assert "titel: FINALE" in win.text_panel.edit.toPlainText()
    win.undo()
    assert win.project.title != "FINALE" and win.project.events == []
