"""Vorlagen: Rundreise, Anwenden ohne Ereignisse, Standard-Vorlage für Neu, kaputte Dateien."""
from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from discowars import presets as PR
from discowars.model import Person, Project, project_from_csv

CSV = Path(__file__).parent / "data" / "wertungen.csv"


def _styled() -> Project:
    p = Project(title="BLINDTEST", style="kassenbon", product_count=5, blind_label="Probe {n}",
                table_seconds=6.5, fps=50.0, width=1280, height=720, video="x.mp4")
    p.style_options = {"akzent": "#FF00AA", "skala": 1.2}
    p.layers = {"tabelle": True, "jetzt_im_test": False, "produktleiste": True}
    p.persons = [Person("A", "Mia"), Person("B", "Lars"), Person("C", "Jo")]
    return p


def test_roundtrip(tmp_path):
    f = PR.save_preset(_styled(), tmp_path / "Mein Look.vorlage.json")
    raw = json.loads(f.read_text(encoding="utf-8"))
    assert raw["format"] == "discowars-vorlage" and raw["version"] == 1 and raw["name"] == "Mein Look"
    assert "events" not in raw and "video" not in raw
    pr = PR.load_preset(f)
    q = PR.apply_preset(Project(), pr)
    src = _styled()
    for k in PR.PRESET_FIELDS:
        a, b = getattr(q, k), getattr(src, k)
        assert (a == b) if k != "persons" else [(x.key, x.name) for x in a] == [(x.key, x.name) for x in b], k
    assert q.video == ""


def test_apply_changes_no_events(tmp_path):
    p = project_from_csv(CSV, video="folge.mp4")
    before = [vars(e).copy() for e in p.events]
    PR.apply_preset(p, PR.load_preset(PR.save_preset(_styled(), tmp_path / "x.vorlage.json")))
    assert [vars(e) for e in p.events] == before
    assert p.video == "folge.mp4"
    assert p.style == "kassenbon" and p.fps == 50.0 and p.persons[0].name == "Mia"


def test_list_presets_and_default(tmp_path):
    d = tmp_path / "vorlagen"
    assert PR.list_presets(d) == []
    assert PR.new_project(d).style == Project().style
    PR.save_preset(_styled(), PR.preset_path_for(d, "Zebra"))
    PR.save_preset(Project(style="led"), PR.preset_path_for(d, "Standard"))
    PR.save_preset(Project(), PR.preset_path_for(d, "alpha/beta"))
    names = [n for n, _ in PR.list_presets(d)]
    assert names == ["Standard", "alpha_beta", "Zebra"]
    assert PR.new_project(d).style == "led"
    assert PR.new_project(d).events == []
    # kaputte Standard-Vorlage: Neu fällt auf Werkseinstellung zurück
    (d / PR.DEFAULT_PRESET_FILE).write_text("{kaputt", encoding="utf-8")
    assert PR.new_project(d).style == Project().style


@pytest.mark.parametrize("content, words", [
    ("{kaputt", "beschädigt"),
    ("[1, 2]", "keine DiscoWars-Vorlage"),
    ('{"format": "discowars-punkte", "events": []}', "Projektdatei, keine Vorlage"),
    ('{"format": "discowars-vorlage", "version": 9}', "neueren Programmversion"),
    ('{"format": "discowars-vorlage", "version": 1, "fps": "schnell"}', "„fps“ muss eine Zahl sein"),
    ('{"format": "discowars-vorlage", "version": 1, "persons": [{"name": "X"}]}', "Schlüssel"),
    ('{"format": "discowars-vorlage", "version": 1, "width": -5}', "außerhalb"),
])
def test_broken_file_gives_german_error(tmp_path, content, words):
    f = tmp_path / "kaputt.vorlage.json"
    f.write_text(content, encoding="utf-8")
    with pytest.raises(ValueError) as ei:
        PR.load_preset(f)
    assert words in str(ei.value)
    assert "Traceback" not in str(ei.value) and "Expecting" not in str(ei.value)


def test_binary_file(tmp_path):
    f = tmp_path / "bild.vorlage.json"
    f.write_bytes(os.urandom(64) + b"\xff\xfe\x00")
    with pytest.raises(ValueError, match="Vorlage"):
        PR.load_preset(f)


# ---------------------------------------------------------------- GUI
def test_gui_apply_undo_and_new_uses_default(qtbot, monkeypatch, tmp_path):
    pytest.importorskip("pytestqt")
    from PySide6.QtWidgets import QMessageBox

    from discowars.gui import util as U
    from discowars.gui.main_window import MainWindow

    w = MainWindow(project_from_csv(CSV))
    monkeypatch.setattr(w, "_ask_save", lambda: QMessageBox.StandardButton.Discard)
    qtbot.addWidget(w)
    s = w.settings
    n_events = len(w.project.events)
    # eigene Vorlage speichern
    w.project.style = "led"
    w.project.persons[0].name = "Mia"
    path = s.save_preset_as("Sendung B")
    assert path == U.presets_dir() / "Sendung B.vorlage.json"
    assert s.preset_combo.currentText() == "Sendung B"
    # Werkseinstellung anwenden -> Rückgängig stellt den Look wieder her
    s.preset_combo.setCurrentIndex(s.preset_combo.findData("@werkseinstellung"))
    s.apply_selected_preset()
    assert w.project.style == Project().style and w.project.persons[0].name == "Sven"
    assert len(w.project.events) == n_events
    assert s.style_combo.currentData() == w.project.style
    w.undo()
    assert w.project.style == "led" and w.project.persons[0].name == "Mia"
    assert len(w.project.events) == n_events
    # als Standard markieren -> Datei › Neu nutzt sie
    s.preset_combo.setCurrentIndex(s.preset_combo.findData(str(path)))
    assert s.mark_selected_as_default()
    assert (U.presets_dir() / PR.DEFAULT_PRESET_FILE).is_file()
    assert s.preset_combo.itemText(0) == "Standard"
    w.new_project()
    assert w.project.events == [] and w.project.style == "led" and w.project.persons[0].name == "Mia"
    # Werkseinstellung als Standard -> eigene Standard-Datei weg
    s.preset_combo.setCurrentIndex(s.preset_combo.findData("@werkseinstellung"))
    assert s.mark_selected_as_default()
    assert not (U.presets_dir() / PR.DEFAULT_PRESET_FILE).exists()
    w.new_project()
    assert w.project.style == Project().style
    w.dirty = False


def test_gui_import_export(qtbot, monkeypatch, tmp_path):
    pytest.importorskip("pytestqt")
    from PySide6.QtWidgets import QMessageBox

    from discowars.gui import util as U
    from discowars.gui.main_window import MainWindow

    w = MainWindow()
    qtbot.addWidget(w)
    w.project.style = "kassenbon"
    out = tmp_path / "fuer_lars"
    assert w.export_preset(str(out))
    exported = tmp_path / "fuer_lars.vorlage.json"
    assert PR.load_preset(exported)["style"] == "kassenbon"
    dst = w.import_preset(str(exported))
    assert dst is not None and dst.parent == U.presets_dir()
    assert w.settings.preset_combo.currentData() == str(dst)
    # kaputte Datei: verständliche Meldung statt Absturz
    bad = tmp_path / "kaputt.vorlage.json"
    bad.write_text("nix", encoding="utf-8")
    msgs = []
    monkeypatch.setattr(QMessageBox, "critical", lambda *a, **k: msgs.append(a[2]))
    assert w.import_preset(str(bad)) is None
    assert msgs and "beschädigt" in msgs[0]
    w.dirty = False
