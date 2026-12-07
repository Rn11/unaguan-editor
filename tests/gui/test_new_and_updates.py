from PySide6.QtWidgets import QMessageBox

from cs2clipper.core import updates
from cs2clipper.gui import update_check
from cs2clipper.gui.main_window import BG_NEW, MainWindow

V1 = "cs2_001:\n0:01\t0:03\talt\ncs2_002:\n0:02\t0:04\tauch alt\n"
V2 = "cs2_001:\n\n0:01\t0:03\talt, Kommentar geändert\n0:05\t0:07\tneu\ncs2_002:\n0:02\t0:04\tauch alt\n"


def make(qtbot, monkeypatch):
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: QMessageBox.Ok)
    w = MainWindow()
    qtbot.addWidget(w)
    return w


def test_new_clips_highlighted_after_restart(qtbot, monkeypatch, tmp_path):
    notes = tmp_path / "n.txt"
    notes.write_text(V1, encoding="utf-8")
    w = make(qtbot, monkeypatch)
    w.add_notes([notes])
    w.parse_and_assign()
    assert "erster Start" in w.summary.text()
    assert not w.new_ids and not w.seen_btn.isEnabled()

    notes.write_text(V2, encoding="utf-8")       # Notizdatei wächst
    w2 = make(qtbot, monkeypatch)                 # nächster Start
    w2.add_notes([notes])
    w2.parse_and_assign()
    assert "1 neu seit dem letzten Start" in w2.summary.text()
    t = w2.clip_table
    new_rows = [r for r in range(t.rowCount()) if t.item(r, 10).text() == "neu"]
    assert [t.item(r, 7).text() for r in new_rows] == ["neu"]
    assert t.item(new_rows[0], 0).background().color() == BG_NEW
    w2.only_new.setChecked(True)
    assert t.rowCount() == 1
    w2.mark_all_seen()
    assert not w2.new_ids and not w2.only_new.isChecked() and t.rowCount() == 3


def test_update_check_shows_link(qtbot, monkeypatch):
    w = make(qtbot, monkeypatch)
    info = updates.UpdateInfo("9.9.9", "https://dl/Setup.exe", "https://page")
    w.update_checker._check = lambda: info
    w.check_updates()
    qtbot.waitUntil(lambda: w.update_info is not None, timeout=5000)
    assert w.update_label.isVisible() or not w.isVisible()
    assert "https://dl/Setup.exe" in w.update_label.text() and "9.9.9" in w.update_label.text()


def test_update_check_error_is_silent_unless_manual(qtbot, monkeypatch):
    shown = []
    w = make(qtbot, monkeypatch)
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: shown.append(a[2]) or QMessageBox.Ok)

    def boom():
        raise OSError("kein Netz")
    w.update_checker._check = boom
    with qtbot.waitSignal(w.update_checker.done, timeout=5000):
        w.check_updates(manual=False)
    assert not shown and not w.update_label.isVisible()
    with qtbot.waitSignal(w.update_checker.done, timeout=5000):
        w.check_updates(manual=True)
    assert shown and "kein Netz" in shown[0]


def test_update_setting_toggle(qtbot, monkeypatch):
    monkeypatch.delenv("CS2CLIPPER_NO_UPDATE_CHECK")
    started = []
    monkeypatch.setattr(update_check.UpdateChecker, "start", lambda self, manual=False: started.append(manual))
    w = make(qtbot, monkeypatch)
    assert w.auto_update_action.isChecked() and started == [False]
    w.auto_update_action.setChecked(False)
    assert update_check.enabled() is False
    make(qtbot, monkeypatch)
    assert started == [False]               # beim zweiten Start nicht mehr geprüft
