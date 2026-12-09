"""GUI: Aussehen bearbeiten (Farbschema, Farbfelder, Beispiel-Vorschau, Vorlage überschreiben)."""
import pytest

pytest.importorskip("PySide6")
pytest.importorskip("pytestqt")

from PySide6.QtWidgets import QMessageBox  # noqa: E402

from discowars import presets as PR  # noqa: E402
from discowars import render as R  # noqa: E402
from discowars import styles as ST  # noqa: E402
from discowars.gui.main_window import MainWindow  # noqa: E402
from discowars.gui.settings_panel import HIGHLIGHT, ColorButton  # noqa: E402


@pytest.fixture
def win(qtbot, monkeypatch):
    w = MainWindow()
    monkeypatch.setattr(w, "_ask_save", lambda: QMessageBox.StandardButton.Discard)
    qtbot.addWidget(w)
    w.resize(1600, 900)
    w.show()
    qtbot.waitExposed(w)
    w.tabs.setCurrentWidget(w.settings)
    yield w
    w.dirty = False


def test_sample_preview_only_while_settings_tab_open(win):
    s = win.settings
    assert s.sample_cb.isChecked()          # leeres Projekt -> Beispiel an
    proj, t = s.preview_source(win.project, 0.0)
    assert proj is not win.project and proj.events and t > 0
    win.render_overlay()
    assert win.preview.overlay_image is not None
    win.tabs.setCurrentIndex(0)
    proj, _t = s.preview_source(win.project, 0.0)
    assert proj is win.project
    assert win.project.events == []


def test_hover_highlights_color_in_preview(win):
    s = win.settings
    base = R.frame_key(*s.preview_source(win.project, 0.0))
    s._highlight("akzent")
    proj, t = s.preview_source(win.project, 0.0)
    assert proj.style_options["akzent"] == HIGHLIGHT
    assert R.frame_key(proj, t) != base
    assert "akzent" not in win.project.style_options     # nur Vorschau
    s._highlight(None)
    assert R.frame_key(*s.preview_source(win.project, 0.0)) == base


def test_live_color_then_commit(win):
    s = win.settings
    s._live_color("hintergrund", "#334455")
    assert s.preview_source(win.project, 0.0)[0].style_options["hintergrund"] == "#334455"
    assert not win.dirty
    s._live_color("hintergrund", None)
    btn = s.opt_widgets["hintergrund"]
    assert isinstance(btn, ColorButton)
    btn.set_color("#334455")
    btn.on_change("#334455")
    assert win.project.style_options["hintergrund"] == "#334455"
    assert win.dirty
    win.undo()
    assert "hintergrund" not in win.project.style_options


def test_scheme_then_single_reset(win):
    s = win.settings
    s.style_combo.setCurrentIndex(s.style_combo.findData("show"))
    idx = next(i for i in range(s.scheme_combo.count()) if (s.scheme_combo.itemText(i) or "").startswith("Blau"))
    colors = s.scheme_combo.itemData(idx)
    s._scheme_chosen(idx)
    assert win.project.style_options["akzent"] == colors["akzent"]
    assert win.project.style_options["tabelle_hg"] == colors["hintergrund"]
    assert s.scheme_combo.currentIndex() == 0
    assert s.opt_widgets["akzent"].color == colors["akzent"]
    s._reset_opt("akzent")
    assert "akzent" not in win.project.style_options
    assert s.opt_widgets["akzent"].color == "#FF7A1A"


def test_all_styles_build_color_fields(win):
    s = win.settings
    for i in range(s.style_combo.count()):
        s.style_combo.setCurrentIndex(i)
        sid = s.style_combo.currentData()
        keys = {o["key"] for o in R.style_options_schema(sid) if o["type"] == "color"}
        assert keys <= set(s.opt_widgets), sid
        win.render_overlay()
        assert "Vorschau-Fehler" not in win.statusBar().currentMessage()


def test_size_slider_changes_option(win):
    s = win.settings
    s.opt_widgets["badge_skala"].setValue(1.4)
    assert win.project.style_options["badge_skala"] == pytest.approx(1.4)


def test_overwrite_preset(win, monkeypatch):
    s = win.settings
    path = s.save_preset_as("Meine Show")
    assert path is not None
    s._set_opt("akzent", "#00AA00")
    assert s.overwrite_selected_preset(confirm=False) == path
    assert PR.load_preset(path)["style_options"]["akzent"] == "#00AA00"
    # Werkseinstellung überschreiben -> landet als Standard-Vorlage
    s.refresh_presets()
    s.preset_combo.setCurrentIndex(s.preset_combo.findText(PR.DEFAULT_PRESET_NAME))
    out = s.overwrite_selected_preset(confirm=False)
    assert out is not None and out.name == PR.DEFAULT_PRESET_FILE
    assert ST.schemes()
