import pytest


@pytest.fixture(autouse=True)
def _discowars_state(tmp_path, monkeypatch):
    """Autosave/„Zuletzt geöffnet“ nicht ins echte Benutzerprofil schreiben."""
    monkeypatch.setenv("DISCOWARS_STATE_DIR", str(tmp_path / "_dw_state"))
    monkeypatch.setenv("DISCOWARS_NO_UPDATE_CHECK", "1")
