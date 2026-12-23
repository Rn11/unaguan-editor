import pytest


@pytest.fixture(autouse=True)
def _discowars_state(tmp_path, monkeypatch):
    """Autosave/„Zuletzt geöffnet“ nicht ins echte Benutzerprofil schreiben."""
    monkeypatch.setenv("DISCOWARS_STATE_DIR", str(tmp_path / "_dw_state"))
    monkeypatch.setenv("DISCOWARS_NO_UPDATE_CHECK", "1")


@pytest.fixture(autouse=True)
def _no_text_question(monkeypatch):
    """Fenster mit nicht übernommenem Text schließen, ohne dass der Test an der Rückfrage hängt."""
    try:
        from discowars.gui.main_window import MainWindow
    except ImportError:
        return
    monkeypatch.setattr(MainWindow, "_ask_drop_text", lambda _self: True)
