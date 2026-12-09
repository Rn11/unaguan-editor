"""Regressionstests aus dem Review (Bedienabläufe, Randfälle, Fehlermeldungen)."""
import json
from pathlib import Path

import pytest

from discowars import model as M
from discowars import package as P
from discowars.model import Event

DATA = Path(__file__).parent / "data"
CSV = DATA / "wertungen.csv"


# ---------------------------------------------------------------- Modell / Paket (ohne GUI)
def test_shift_events_and_negative_check():
    p = M.project_from_csv(CSV)
    neg = M.shift_events(p.events, -255)
    assert neg == sum(1 for e in M.import_csv(CSV) if e.t < 255)
    assert p.sorted_events()[-1].t == pytest.approx(415.9 - 255)
    w = M.check(p, duration=177.0)
    # eine zusammengefasste Meldung statt einer pro Ereignis mit falscher Zeit „0:00.0“
    assert sum("vor 0:00" in x for x in w) == 1
    assert not any("Zeit ist negativ" in x for x in w)


def test_package_skips_negative_times(tmp_path):
    p = M.project_from_csv(CSV)
    M.shift_events(p.events, -255)
    ivs = P.layer_intervals(p)
    assert all(a >= 0 for iv in ivs.values() for a, _ in iv)
    out = P.export_package(p, tmp_path / "paket", end=2.0)
    rows = (out / "platzierung.csv").read_text(encoding="utf-8").splitlines()[2:]
    assert rows and all(float(r.split(";")[1]) >= 0 for r in rows)
    assert not any(x.name.startswith("-") for x in out.rglob("*"))
    assert P.tc(-3.2) == "00m00_00s"


@pytest.mark.parametrize("content, needle", [
    ('{"format": "discowars-punkte", "events": [{"t": "x"', "beschädigt"),
    ('{"format": "discowars-punkte", "events": [{"t": "abc", "kind": "test"}]}', "Ereignis Nr. 1"),
    ('{"events": [{"kind": "test"}]}', "Feld 't' fehlt"),
    ('{"persons": [{"name": "x"}]}', "Personen"),
    ('[1, 2, 3]', "keine DiscoWars-Projektdatei"),
])
def test_broken_json_gives_german_error(tmp_path, content, needle):
    f = tmp_path / "kaputt.punkte.json"
    f.write_text(content, encoding="utf-8")
    with pytest.raises(ValueError) as ei:
        M.load_project(f)
    assert needle in str(ei.value)
    assert "Expecting" not in str(ei.value) and "object has no attribute" not in str(ei.value)


def test_csv_from_excel_cp1252_and_comma(tmp_path):
    f = tmp_path / "excel.csv"
    f.write_bytes("Zeit;Typ;Produkt;Person;Punkte;Text;Zitat\r\n1,5;test;1;;;;Grüße\r\n3;punkte;1;A;7,5;;\r\n"
                  .encode("cp1252"))
    ev = M.import_csv(f)
    assert [(e.t, e.kind, e.points) for e in ev] == [(1.5, "test", None), (3.0, "punkte", 7.5)]
    assert ev[0].quote == "Grüße"
    g = tmp_path / "komma.csv"
    g.write_text("zeit,typ,produkt\n1,test,1\n", encoding="utf-8")
    assert [e.kind for e in M.import_csv(g)] == ["test"]


def test_csv_bad_product_message(tmp_path):
    f = tmp_path / "x.csv"
    f.write_text("zeit;typ;produkt\n1;test;x\n", encoding="utf-8")
    with pytest.raises(ValueError, match="Zeile 2: Produktnummer „x“"):
        M.import_csv(f)


def test_csv_roundtrip_has_bom(tmp_path):
    ev = M.import_csv(CSV)
    out = tmp_path / "ü ä.csv"
    M.export_csv(ev, out)
    assert out.read_bytes().startswith(b"\xef\xbb\xbf")
    assert len(M.import_csv(out)) == len(ev)


def test_save_project_failure_leaves_no_tmp(tmp_path):
    target = tmp_path / "ordner"
    target.mkdir()
    with pytest.raises(OSError):
        M.save_project(M.Project(), target)      # Ziel ist ein Ordner
    assert not (tmp_path / "ordner.tmp").exists()


def test_preview_video_unwritable_target(tmp_path):
    blocker = tmp_path / "datei"
    blocker.write_text("x")
    p = M.Project(events=[Event(0.5, "test", product=1)])
    with pytest.raises(OSError):
        P.export_preview_video(p, blocker / "x.mp4", end=1.0)


# ---------------------------------------------------------------- GUI
pytest.importorskip("PySide6")
pytest.importorskip("pytestqt")

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402

from discowars.gui import util as U  # noqa: E402
from discowars.gui.main_window import MainWindow, parse_signed_time  # noqa: E402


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
    w.dirty = False


def _focus_key(qtbot, k, mod=Qt.KeyboardModifier.NoModifier):
    qtbot.keyClick(QApplication.focusWidget(), k, mod)


def test_parse_signed_time():
    assert parse_signed_time("-4:15") == -255
    assert parse_signed_time("+10,5") == 10.5
    assert parse_signed_time("−0:02") == -2
    with pytest.raises(ValueError):
        parse_signed_time("abc")


def test_shift_times_menu_and_undo(win):
    win.open_path(str(CSV))
    acts = [a.text() for m in win.menuBar().actions() if m.text() == "&Bearbeiten" for a in m.menu().actions()]
    assert "Alle Zeiten verschieben …" in acts
    first = win.project.sorted_events()[-1].t
    win.ask_shift = lambda: -255.0
    win.shift_times_dialog()
    assert win.project.sorted_events()[-1].t == pytest.approx(first - 255)
    win.update_checks()
    assert "vor 0:00" in win.check_list.item(0).text()
    win.undo()
    assert win.project.sorted_events()[-1].t == pytest.approx(first)


def test_transport_click_returns_focus_from_spinbox(qtbot, win):
    """Produktanzahl geändert, dann ▶ geklickt: Ziffern dürfen nicht im Zahlenfeld landen."""
    s = win.settings
    win.tabs.setCurrentWidget(s)
    s.count_spin.setFocus()
    qtbot.waitUntil(lambda: QApplication.focusWidget() is s.count_spin)
    win.tabs.setCurrentIndex(0)
    win.play_btn.click()
    win.transport.pause()
    assert QApplication.focusWidget() is win.preview
    count = win.project.product_count
    win.seek(2)
    _focus_key(qtbot, Qt.Key.Key_N)
    _focus_key(qtbot, Qt.Key.Key_Q)
    _focus_key(qtbot, Qt.Key.Key_3)
    assert win.project.product_count == count
    assert [(e.kind, e.points) for e in win.project.events] == [("test", None), ("punkte", 3)]


def test_typing_in_settings_is_not_a_command(qtbot, win):
    s = win.settings
    win.tabs.setCurrentWidget(s)
    s.title_edit.setFocus()
    qtbot.waitUntil(lambda: QApplication.focusWidget() is s.title_edit)
    s.title_edit.clear()
    qtbot.keyClicks(s.title_edit, "Neue Testpause 7")
    qtbot.keyClick(s.title_edit, Qt.Key.Key_Return)
    assert win.project.title == "Neue Testpause 7"
    assert win.project.events == []


def test_delete_key_ignored_on_settings_tab(qtbot, win):
    win.seek(1)
    win.capture_test()
    win.tabs.setCurrentWidget(win.settings)
    win.settings.layer_checks["tabelle"].setFocus()
    assert not win.handle_key(Qt.Key.Key_Delete, Qt.KeyboardModifier.NoModifier)
    assert len(win.project.events) == 1


def test_full_episode_by_keyboard(qtbot, win, tmp_path):
    """Neue Folge von Null: 3 Produkte, Korrektur, halbe Punkte, Auflösung, Endstand, speichern, exportieren."""
    win.new_project()
    win.settings.count_spin.setValue(3)
    win.table.setFocus()                     # Tasten müssen auch mit Fokus in der Tabelle greifen
    K = Qt.Key

    def at(t, *keys):
        win.seek(t)
        for k in keys:
            mod = Qt.KeyboardModifier.NoModifier
            if isinstance(k, tuple):
                k, mod = k
            _focus_key(qtbot, k, mod)
    at(2, K.Key_N)
    at(10, K.Key_Q, K.Key_7)
    at(12, K.Key_P, K.Key_6, K.Key_Plus)                       # 6,5
    at(14, K.Key_Q, K.Key_8)                                   # Korrektur 7 -> 8
    at(20, K.Key_N)
    at(25, K.Key_Q, K.Key_0)                                   # 10
    at(26, K.Key_P, (K.Key_5, Qt.KeyboardModifier.ShiftModifier))   # 5,5
    at(30, K.Key_N)
    at(33, K.Key_P, K.Key_4)
    at(34, K.Key_Q, K.Key_9, K.Key_Comma)                      # 9,5
    at(40, K.Key_E)
    names = iter(["Aldi", "Lidl", "Gut & Günstig"])
    win.ask_reveal = lambda n: (n, next(names))
    at(42, K.Key_A)
    at(44, K.Key_A)
    at(46, K.Key_A)
    at(48, K.Key_T)
    pts = [(e.product, e.person, e.points) for e in win.project.events if e.kind == "punkte"]
    assert pts == [(1, "A", 7), (1, "B", 6.5), (1, "A", 8), (2, "A", 10), (2, "B", 5.5), (3, "B", 4), (3, "A", 9.5)]
    assert [e.text for e in win.project.events if e.kind == "aufloesung"] == ["Aldi", "Lidl", "Gut & Günstig"]
    assert M.check(win.project) == []
    dst = tmp_path / "Mein Ördner" / "Folge 1 – Käse.punkte.json"
    dst.parent.mkdir()
    assert win.save_to(str(dst))
    w2 = MainWindow()
    qtbot.addWidget(w2)
    assert w2.open_path(str(dst))
    assert w2.project.to_dict() == win.project.to_dict()
    out = tmp_path / "Mein Ördner" / "Paket ä"
    r = w2.start_package_export(str(out), start=9.0, end=16.0, notify=False, show_dialog=False)
    qtbot.waitUntil(lambda: r.done, timeout=60000)
    assert r.error is None, r.error
    assert (out / "platzierung.csv").read_text(encoding="utf-8").count("\n") > 2


def test_open_broken_file_shows_german_message(win, tmp_path, monkeypatch):
    shown = []
    monkeypatch.setattr(QMessageBox, "critical", staticmethod(lambda *a, **k: shown.append(a[2])))
    f = tmp_path / "kaputt.punkte.json"
    f.write_text("{", encoding="utf-8")
    assert not win.open_path(str(f))
    assert "beschädigt" in shown[-1]
    assert not win.open_path(str(tmp_path / "fehlt.punkte.json"))
    assert "nicht gefunden" in shown[-1]


def test_export_error_is_friendly(qtbot, win, tmp_path, monkeypatch):
    def boom(*a, **k):
        raise PermissionError(13, "Permission denied", str(tmp_path / "x"))
    monkeypatch.setattr(P, "export_package", boom)
    errors = []
    monkeypatch.setattr(QMessageBox, "critical", staticmethod(lambda *a, **k: errors.append(a[2])))
    win.seek(1)
    win.capture_test()
    r = win.start_package_export(str(tmp_path / "p"), notify=False, show_dialog=False)
    qtbot.waitUntil(lambda: r.done, timeout=10000)
    assert "Keine Berechtigung" in r.error
    assert errors and "Keine Berechtigung" in errors[0]


def test_empty_project_package_dialog_hint(win, monkeypatch):
    infos = []
    monkeypatch.setattr(QMessageBox, "information", staticmethod(lambda *a, **k: infos.append(a[2])))
    from PySide6.QtWidgets import QFileDialog
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", staticmethod(lambda *a, **k: pytest.fail("Dialog")))
    win.export_package_dialog()
    assert infos and "keine Ereignisse" in infos[0]


def test_friendly_error_texts():
    assert "voll" in U.friendly_error(OSError(28, "No space left on device"))
    assert U.friendly_error(ValueError("x")) == "x"
