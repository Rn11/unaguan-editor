"""Stabilität: Export ersetzt sauber, Dateien überleben Sperren und kaputte Zeichen, nichts geht still verloren."""
import errno
import json
import os
import sys
import threading
import time
from pathlib import Path

import pytest

from discowars import model as M
from discowars import package
from discowars import presets as PR
from discowars import prompt_kit as PK
from discowars import transcript as T
from discowars import vorgabe as V
from discowars.model import Event, Project

SMALL = {"width": 320, "height": 180, "fps": 10.0}


def small_project(**kw):
    return Project(events=[Event(1.0, "test", product=1), Event(3.0, "punkte", product=1, person="A", points=7)],
                   **SMALL, **kw)


def files(folder: Path) -> dict:
    return {p.relative_to(folder).as_posix(): p.read_bytes() for p in folder.rglob("*") if p.is_file()}


# ---------------------------------------------------------------- Overlay-Paket
def test_second_export_leaves_no_old_images(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    package.export_package(small_project(), a)
    # Überzählige Bilder einer früheren, längeren Sequenz: VEGAS würde sie mit einlesen
    seq = next(p for p in (a / "jetzt_im_test").iterdir() if p.is_dir())
    (seq / f"{seq.name}_00099.png").write_bytes(b"alt")
    (a / "tabelle" / "99m00_00s_tabelle.png").write_bytes(b"alt")
    (a / "tabelle" / "meine Notiz.txt").write_text("behalten")
    package.export_package(small_project(), a)
    package.export_package(small_project(), b)
    got = files(a)
    assert got.pop("tabelle/meine Notiz.txt") == b"behalten"
    assert got == files(b)


@pytest.mark.parametrize("how", ["cancel", "error"])
def test_failed_export_keeps_the_old_package(tmp_path, monkeypatch, how):
    out = tmp_path / "paket"
    package.export_package(small_project(), out)
    before = files(out)
    if how == "cancel":
        with pytest.raises(package.Cancelled):
            package.export_package(small_project(title="NEU"), out, cancel=lambda: True)
    else:
        def full(*_a):
            raise OSError(errno.ENOSPC, "No space left on device")
        monkeypatch.setattr(package, "_save_png", full)
        with pytest.raises(OSError):
            package.export_package(small_project(title="NEU"), out)
    assert files(out) == before
    with pytest.raises((package.Cancelled, OSError)):
        package.export_package(small_project(), tmp_path / "neu", cancel=lambda: True)
    assert not (tmp_path / "neu").exists()


def test_package_in_use_keeps_the_old_package(tmp_path, monkeypatch):
    """Ein Bild ist in VEGAS geöffnet: Ordner lässt sich nicht umbenennen."""
    out = tmp_path / "paket"
    package.export_package(small_project(), out)
    before = files(out)
    real = package.replace_file

    def locked(src, dst):
        if Path(src) == out / "tabelle":
            raise PermissionError(errno.EACCES, "Access is denied", str(src))
        real(src, dst)
    monkeypatch.setattr(package, "replace_file", locked)
    with pytest.raises(PermissionError):
        package.export_package(small_project(style="led"), out)
    assert files(out) == before


# ---------------------------------------------------------------- Kontrollvideo
@pytest.mark.skipif(sys.platform == "win32", reason="Ersatz-ffmpeg ist ein Shell-Skript")
def test_cancel_works_while_ffmpeg_hangs(tmp_path, monkeypatch):
    from discowars import tools
    fake = tmp_path / "ffmpeg"
    fake.write_text("#!/bin/sh\nexec sleep 60\n")
    fake.chmod(0o755)
    monkeypatch.setattr(tools, "require_tool", lambda _n: fake)
    stop = threading.Event()
    threading.Timer(0.5, stop.set).start()
    t = time.monotonic()
    with pytest.raises(package.Cancelled):
        package.export_preview_video(small_project(), tmp_path / "v.mp4", end=20, cancel=stop.is_set)
    assert time.monotonic() - t < 10
    assert not (tmp_path / "v.mp4").exists() and not (tmp_path / "v.teil.mp4").exists()


# ---------------------------------------------------------------- Dateien
def test_save_waits_for_a_briefly_locked_file(tmp_path, monkeypatch):
    f = tmp_path / "p.punkte.json"
    M.save_project(Project(title="ALT"), f)
    real, calls = os.replace, []

    def locked(a, b):
        calls.append(a)
        if len(calls) < 3:
            raise PermissionError(errno.EACCES, "Access is denied")
        real(a, b)
    monkeypatch.setattr(M.os, "replace", locked)
    M.save_project(Project(title="NEU"), f)
    assert M.load_project(f).title == "NEU" and len(calls) == 3


def test_broken_characters_do_not_block_saving(tmp_path):
    bad = "Eis \ud83d"
    p = Project(title=bad, ai={"context": bad}, events=[Event(1, "aufloesung", product=1, text=bad)])
    M.save_project(p, tmp_path / "p.json")
    assert M.load_project(tmp_path / "p.json").events[0].text == "Eis ?"
    f = PR.save_preset(p, PR.preset_path_for(tmp_path, bad))
    assert PR.load_preset(f)["title"] == "Eis ?"
    tpl = PK.PromptTemplate.universal()
    tpl.name = bad
    assert PK.save_template(tpl, tmp_path).exists()
    assert len(PR.preset_path_for(tmp_path, "x" * 400).name) < 200


@pytest.mark.parametrize("parse", [lambda s: V.parse_text("titel" + s + "x", Project().persons),
                                   lambda s: T.parse_transcript_text(s + "x", "txt")])
def test_long_gaps_do_not_freeze(parse):
    t = time.monotonic()
    parse(" " * 100_000)
    assert time.monotonic() - t < 3


def test_meta_lines_still_read():
    v = V.parse_text("  Titel : Eis\nprodukte\t= 5\nEndstand-Dauer: 9", Project().persons)
    assert v.meta == {"title": "Eis", "product_count": 5, "table_seconds": 9.0} and not v.errors


# ---------------------------------------------------------------- Oberfläche
pytest.importorskip("PySide6")
pytest.importorskip("pytestqt")

from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402

from discowars.gui import app as A  # noqa: E402
from discowars.gui import util as U  # noqa: E402
from discowars.gui.dialogs import RevealDialog  # noqa: E402
from discowars.gui.main_window import MainWindow  # noqa: E402
from discowars.gui.workers import TaskRunner  # noqa: E402


@pytest.fixture
def win(qtbot, monkeypatch):
    w = MainWindow()
    w.keep_text = False
    monkeypatch.setattr(w, "_ask_save", lambda: QMessageBox.StandardButton.Discard)
    monkeypatch.setattr(w, "_ask_drop_text", lambda: not w.keep_text)
    qtbot.addWidget(w)
    yield w
    w.keep_text = False


def test_progress_storm_from_a_task(win, qtbot):
    """Viele Meldungen kurz vor dem Ende: der Dialog verschwindet, während er noch aktualisiert wird."""
    win.show()

    def fn(prog, _cancel):
        time.sleep(0.35)             # Dialog ist sichtbar
        for i in range(2000):
            prog(i, 2000, f"Bild {i}")
        return "ok"
    for _ in range(4):
        got = []
        r = TaskRunner(win, "Test", fn, got.append).start()
        qtbot.waitUntil(lambda: r.done, timeout=20000)
        assert got == ["ok"]


def test_unapplied_text_is_not_lost_silently(win, tmp_path):
    win.keep_text = True
    win.text_panel.edit.setPlainText("0:01 test 1\n0:02 kaputt")
    win.text_panel.flush()
    assert win.project.events == []
    win.new_project()
    assert not win.close()
    assert "kaputt" in win.text_panel.edit.toPlainText()
    assert win.tabs.currentWidget() is win.text_panel
    win.keep_text = False
    win.new_project()
    assert "kaputt" not in win.text_panel.edit.toPlainText()


def test_product_number_stays_saveable(win, tmp_path):
    win.add_event(Event(0.0, "test", product=M.MAX_PRODUCT))
    win.capture_test()
    assert not win.model.setData(win.model.index(0, 2), M.MAX_PRODUCT + 1)
    assert win.save_to(str(tmp_path / "p.punkte.json"))
    assert len(M.load_project(tmp_path / "p.punkte.json").events) == 2
    win.add_event(Event(1.0, "aufloesung", product=M.MAX_PRODUCT, text="Eis"))
    assert RevealDialog(M.MAX_PRODUCT, 7, win).nr.maximum() == M.MAX_PRODUCT
    win.seek(5)
    win.ask_reveal = lambda n: (n, "Eis")
    win.capture_reveal()
    win.add_event(Event(2.0, "punkte", product=1, person="A", points=5))
    row = win.model.row_of(next(e for e in win.project.events if e.kind == "punkte"))
    assert not win.model.setData(win.model.index(row, 4), "nan")
    assert win.save() and M.load_project(win.path)


def test_csv_with_large_product_number_stays_saveable(tmp_path):
    (tmp_path / "w.csv").write_text("zeit;typ;produkt\n1;test;999\n", encoding="utf-8")
    p = M.load_any(tmp_path / "w.csv")
    M.save_project(p, tmp_path / "p.json")
    assert M.load_project(tmp_path / "p.json").product_count == 99


def test_failed_undo_keeps_the_step(win, monkeypatch):
    win.add_event(Event(1.0, "ende"))
    with monkeypatch.context() as m:
        m.setattr(win, "_restore", lambda _d: 1 / 0)
        with pytest.raises(ZeroDivisionError):
            win.undo()
    win.undo()
    assert win.project.events == []


def test_unexpected_error_is_logged_and_state_saved(win, monkeypatch, capsys):
    monkeypatch.setattr(sys, "excepthook", sys.excepthook)
    monkeypatch.setattr(A.faulthandler, "enable", lambda *_a: None)
    A.install_error_log(win)
    win.add_event(Event(1.0, "ende"))
    try:
        raise RuntimeError("Testfehler")
    except RuntimeError:
        sys.excepthook(*sys.exc_info())
    assert "Testfehler" in (U.state_dir() / A.ERROR_LOG).read_text(encoding="utf-8")
    assert len(win.backups.available()) == 1
    assert "gesichert" in win.statusBar().currentMessage()
    win._error_log.close()


def test_start_without_reachable_profile_folder(tmp_path, monkeypatch, qtbot):
    f = tmp_path / "datei"
    f.write_text("x")
    monkeypatch.setenv("DISCOWARS_STATE_DIR", str(f / "unter"))
    monkeypatch.setattr(U.tempfile, "gettempdir", lambda: str(tmp_path / "tmp"))
    w = MainWindow()
    qtbot.addWidget(w)
    assert U.state_dir() == tmp_path / "tmp" / "DiscoWars"


def test_unreadable_crash_backup_keeps_the_older_one(qtbot):
    folder = U.state_dir()
    M.save_project(Project(title="GUT"), folder / "autosave.alt.punkte.json")
    (folder / "autosave.punkte.json").write_bytes(b"\0" * 100)       # Stromausfall
    (folder / "autosave.meta.json").write_text(json.dumps({"path": "", "open": True}))
    w = MainWindow()
    qtbot.addWidget(w)
    w.offer_recovery()
    assert [b.load().title for b in w.backups.available()] == ["GUT"]
    assert (folder / "autosave.punkte.json.defekt").exists()


def test_dropped_files_open_after_the_drop(win, qtbot, tmp_path):
    from PySide6.QtCore import QMimeData, QPointF, Qt, QUrl
    from PySide6.QtGui import QDropEvent
    f = tmp_path / "p.punkte.json"
    M.save_project(small_project(title="ABGELEGT"), f)
    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile(str(f))])
    win.dropEvent(QDropEvent(QPointF(5, 5), Qt.DropAction.CopyAction, mime, Qt.MouseButton.LeftButton,
                             Qt.KeyboardModifier.NoModifier))
    assert win.project.title != "ABGELEGT"
    qtbot.waitUntil(lambda: win.project.title == "ABGELEGT", timeout=3000)
    assert QApplication.activeModalWidget() is None
