import pytest
from PySide6.QtWidgets import QMessageBox

from cs2clipper.core import selfupdate, state, updates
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


def _info():
    a = updates.Asset("CS2Clipper-Setup-9.9.9.exe", "https://github.com/s.exe", "0" * 64)
    z = updates.Asset("CS2Clipper-9.9.9-win64.zip", "https://github.com/z.zip", "0" * 64)
    return updates.UpdateInfo("9.9.9", a.url, "https://page", setup=a, zip=z)


@pytest.mark.parametrize("kind,expect", [("setup", "#install"), ("portable", "#install"), ("source", "s.exe")])
def test_update_label_offers_one_click(qtbot, monkeypatch, kind, expect):
    w = make(qtbot, monkeypatch)
    w.update_kind = kind
    w._update_result(_info(), False, "")
    assert expect in w.update_label.text()
    assert ("Jetzt aktualisieren" in w.update_label.text()) == (expect == "#install")


def test_one_click_update_downloads_launches_and_closes(qtbot, monkeypatch, tmp_path):
    w = make(qtbot, monkeypatch)
    w.update_kind = "portable"
    w.show()
    prepared = selfupdate.Prepared("portable", "9.9.9", tmp_path, tmp_path, tmp_path)

    def prep(info, progress, cancelled):
        progress(50, 100)
        return prepared
    w.update_installer._prepare = prep
    launched = []
    w._launch_update = launched.append
    w._update_result(_info(), False, "")
    w._update_link("#install")
    qtbot.waitUntil(lambda: bool(launched), timeout=5000)
    assert launched == [prepared] and not w.isVisible()


def test_one_click_update_error_keeps_app_open(qtbot, monkeypatch):
    warned = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: warned.append(a[2]))
    w = make(qtbot, monkeypatch)
    w.update_kind = "setup"
    w.show()

    def prep(info, progress, cancelled):
        raise selfupdate.UpdateError("Prüfsumme stimmt nicht")
    w.update_installer._prepare = prep
    w._launch_update = lambda p: pytest.fail("darf nicht starten")
    w._update_result(_info(), False, "")
    w.install_update()
    qtbot.waitUntil(lambda: bool(warned), timeout=5000)
    assert "Prüfsumme" in warned[0] and w.isVisible()


def test_failed_update_reported_on_next_start(qtbot, monkeypatch):
    warned = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: warned.append(a[2]))
    state.set_setting(selfupdate.PENDING_KEY, {"version": "99.0.0"})
    make(qtbot, monkeypatch)
    assert warned and "nicht installiert" in warned[0]
    make(qtbot, monkeypatch)
    assert len(warned) == 1


def test_offline_recheck_keeps_found_update_clickable(qtbot, monkeypatch):
    w = make(qtbot, monkeypatch)
    w._update_result(_info(), False, "")
    w._update_result(None, False, "Keine Internetverbindung")
    assert w.update_info is not None and w.update_info.version == "9.9.9"


def test_cut_started_during_download_is_not_killed_silently(qtbot, monkeypatch, tmp_path):
    asked = []
    w = make(qtbot, monkeypatch)
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: asked.append(a[2]) or QMessageBox.No)
    w.show()
    w._launch_update = lambda p: pytest.fail("darf nicht starten")
    work = tmp_path / "arbeit"
    work.mkdir()
    w.cut_worker = object()
    w._update_prepared(selfupdate.Prepared("setup", "9.9.9", tmp_path, work / "s.exe", work), "")
    assert asked and w.isVisible() and not work.exists()
    w.cut_worker = None
