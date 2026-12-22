"""Wiederherstellen nach einem Absturz."""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

pytest.importorskip("PySide6")
pytest.importorskip("pytestqt")

from PySide6.QtCore import QTimer  # noqa: E402
from PySide6.QtWidgets import QApplication, QInputDialog, QMessageBox  # noqa: E402

from discowars import model as M  # noqa: E402
from discowars.gui import util as U  # noqa: E402
from discowars.gui.main_window import MainWindow  # noqa: E402
from discowars.model import Event, Project  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def start(qtbot, monkeypatch):
    """Startet einen Editor; ``answer`` = Antwort auf die Frage nach dem Absturz."""
    def make(answer=None):
        w = MainWindow()
        w.asked = []
        monkeypatch.setattr(w, "_ask_save", lambda: QMessageBox.StandardButton.Discard)
        if answer is not None:
            monkeypatch.setattr(w, "_ask_recovery", lambda b, n: w.asked.append((b.title, n)) or answer)
        qtbot.addWidget(w)
        if answer is not None:
            w.offer_recovery()
        return w
    return make


def crash(w):
    """Prozessende ohne closeEvent: Sperre weg, Sicherung bleibt liegen."""
    w._autosave_timer.stop()
    w.backups.release()


def edited(w, t=2.0):
    w.add_event(Event(t, "test", product=1))
    assert w.autosave() is not None
    return w


def test_crash_offers_and_restores(start, tmp_path):
    dst = tmp_path / "Folge 7.punkte.json"
    w = start()
    assert w.save_to(str(dst))
    crash(edited(w))
    w2 = start(answer=True)
    assert w2.asked == [("Folge 7.punkte.json", 1)]
    assert len(w2.project.events) == 1 and w2.dirty and w2.path == str(dst)
    crash(w2)                                   # gleich noch ein Absturz: Stand ist weiter gesichert
    w3 = start(answer=True)
    assert len(w3.project.events) == 1
    assert w3.save()
    assert len(M.load_project(dst).events) == 1
    crash(w3)
    assert start(answer=True).asked == []       # gespeichert -> nichts mehr anzubieten


def test_declined_is_not_asked_again_but_in_menu(start):
    crash(edited(start()))
    w = start(answer=False)
    assert len(w.asked) == 1 and w.project.events == []
    w.close()
    w = start(answer=False)
    assert w.asked == []
    w.restore_autosave()
    assert len(w.project.events) == 1


@pytest.mark.parametrize("how", ["close", "new", "open"])
def test_discarded_changes_are_not_offered(start, tmp_path, how):
    other = tmp_path / "x.punkte.json"
    M.save_project(Project(), other)
    w = edited(start())
    if how == "close":
        w.close()
    else:
        w.new_project() if how == "new" else w.open_any(str(other))
        crash(w)
    w = start(answer=True)
    assert w.asked == []
    assert len(w.backups.available()) == 1


def test_second_running_editor_is_no_crash(start):
    a = edited(start())
    b = start(answer=True)
    assert b.asked == []
    edited(edited(b), 5.0)
    b.dirty = False
    b.close()
    crash(a)
    c = start(answer=True)
    assert [e.t for e in c.project.events] == [2.0]


def test_two_crashes_are_offered_one_after_the_other(start):
    a, b = edited(start()), edited(start(), 5.0)
    crash(a)
    crash(b)
    w = start(answer=True)
    first = w.project.events[0].t
    w.dirty = False
    w.close()
    w = start(answer=True)
    assert {first, w.project.events[0].t} == {2.0, 5.0}


def test_leftover_of_older_version_is_not_offered(start):
    folder = U.state_dir()
    M.save_project(Project(events=[Event(1.0, "ende")]), folder / "autosave.punkte.json")
    (folder / "autosave.meta.json").write_text(json.dumps({"path": "", "time": 1}), encoding="utf-8")
    w = start(answer=True)
    assert w.asked == []
    w.restore_autosave()
    assert len(w.project.events) == 1


def test_broken_backup_and_empty_lock_file(start):
    crash(edited(start()))
    folder = U.state_dir()
    (folder / "autosave.lock").write_bytes(b"")          # Stromausfall
    w = start()
    assert len(w.backups.crashed) == 1
    crash(w)
    (folder / "autosave.punkte.json").write_bytes(b"\0" * 50)
    (folder / "autosave.meta.json").write_text("[1]", encoding="utf-8")
    w = start(answer=True)
    assert w.asked == [] and w.autosave() is None
    edited(w)


def test_menu_lets_choose(start, monkeypatch):
    crash(edited(start()))
    w = edited(start(answer=False), 9.0)
    monkeypatch.setattr(QInputDialog, "getItem", lambda *a, **k: (a[3][1], True))
    w.restore_autosave()
    assert [e.t for e in w.project.events] == [2.0]


@pytest.mark.parametrize("label,count", [("Wiederherstellen", 1), ("Nicht wiederherstellen", 0), (None, 0)])
def test_dialog(start, label, count):
    crash(edited(start()))
    w = start()

    def answer():
        box = QApplication.activeModalWidget()
        assert "nicht richtig beendet" in box.text() and "1 Ereignis" in box.informativeText()
        if label is None:
            box.reject()
        else:
            next(b for b in box.buttons() if b.text() == label).click()
    QTimer.singleShot(50, answer)
    w.offer_recovery()
    assert len(w.project.events) == count


def test_killed_process(start):
    """Echter Prozess, hart beendet – Sperrdatei bleibt dabei liegen."""
    code = ("import os\nfrom PySide6.QtWidgets import QApplication\napp = QApplication([])\n"
            "from discowars.gui.main_window import MainWindow\nfrom discowars.model import Event\n"
            "w = MainWindow()\nw.add_event(Event(3.0, 'ende'))\nassert w.autosave()\nos._exit(9)\n")
    env = {**os.environ, "QT_QPA_PLATFORM": "offscreen"}
    r = subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=env, timeout=120)
    assert r.returncode == 9
    assert (U.state_dir() / "autosave.lock").exists()
    w = start(answer=True)
    assert len(w.asked) == 1 and w.project.events[0].kind == "ende"
