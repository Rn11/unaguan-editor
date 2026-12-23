"""Verdeckter Text-Editor: rechnet nicht mit, zeigt beim Öffnen aber den aktuellen Stand."""
import pytest

pytest.importorskip("PySide6")
pytest.importorskip("pytestqt")

from PySide6.QtWidgets import QMessageBox  # noqa: E402

from discowars import vorgabe as V  # noqa: E402
from discowars.gui.main_window import MainWindow  # noqa: E402
from discowars.model import Event, Project  # noqa: E402


@pytest.fixture
def win(qtbot, monkeypatch):
    p = Project(product_count=3, events=[Event(1.0, "test", product=1), Event(5.0, "punkte", 1, "A", 7)])
    w = MainWindow(p)
    monkeypatch.setattr(w, "_ask_save", lambda: QMessageBox.StandardButton.Discard)
    qtbot.addWidget(w)
    w.show()
    qtbot.waitExposed(w)
    return w


def test_hidden_text_editor_catches_up(win, monkeypatch):
    win.tabs.setCurrentWidget(win.ev_tab)
    calls = []
    real = V.to_text
    monkeypatch.setattr(V, "to_text", lambda p: calls.append(1) or real(p))
    win.modify("Punkte", lambda: setattr(win.project.events[1], "points", 3))
    win.modify("Punkte 2", lambda: setattr(win.project.events[1], "points", 4))
    win.undo()
    assert not calls
    win.tabs.setCurrentWidget(win.text_panel)
    assert win.text_panel.edit.toPlainText() == real(win.project)
    assert "7" not in win.text_panel.edit.toPlainText().splitlines()[-1]
    assert not win.text_panel.has_pending_edits()
    # sichtbar: sofort
    win.redo()
    assert win.project.events[1].points == 4
    assert win.text_panel.edit.toPlainText() == real(win.project)


def test_unapplied_text_is_kept_while_hidden(win):
    tp = win.text_panel
    win.tabs.setCurrentWidget(tp)
    tp.live_cb.setChecked(False)
    tp.edit.appendPlainText("9:00 ende")
    typed = tp.edit.toPlainText()
    win.tabs.setCurrentWidget(win.ev_tab)
    win.modify("Punkte", lambda: setattr(win.project.events[1], "points", 3))
    win.tabs.setCurrentWidget(tp)
    assert tp.edit.toPlainText() == typed and tp.has_pending_edits()
    win.undo()          # Rückgängig verwirft ihn wie bisher
    assert tp.edit.toPlainText() == V.to_text(win.project)
