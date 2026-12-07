import pytest


@pytest.fixture(autouse=True)
def _isolated_state(tmp_path, monkeypatch):
    """Kein Test schreibt in %APPDATA% oder fragt GitHub nach Updates."""
    monkeypatch.setenv("CS2CLIPPER_STATE_DIR", str(tmp_path / "_state"))
    monkeypatch.setenv("CS2CLIPPER_NO_UPDATE_CHECK", "1")
