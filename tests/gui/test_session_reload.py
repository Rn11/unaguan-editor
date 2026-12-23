"""Letzte Sitzung merken und Notizdateien live neu einlesen."""
import os
import time
from pathlib import Path

import pytest
from PySide6.QtWidgets import QMessageBox

from cs2clipper.core.fsutil import replace_retry
from cs2clipper.gui import session
from cs2clipper.gui.main_window import MainWindow

NOTES = """cs2_001:
0:01\t0:03\terster
0:05\t0:07\tzweiter
cs2_002:
0:02\t0:04\tdritter
"""


@pytest.fixture
def boxes(monkeypatch):
    seen = []
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: QMessageBox.Ok)
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: seen.append(a) or QMessageBox.Ok)
    return seen


@pytest.fixture
def make_win(qtbot, boxes):
    def make():
        w = MainWindow()
        w.notes_watcher._timer.setInterval(50)
        qtbot.addWidget(w)
        w.show()
        return w
    return make


@pytest.fixture
def notes(tmp_path):
    p = tmp_path / "notizen.txt"
    p.write_text(NOTES, encoding="utf-8")
    return p


def write(p: Path, text: str) -> None:
    """Schreiben und sicherstellen, dass sich Zeitstempel/Größe für die Prüfung unterscheiden."""
    before = p.stat().st_mtime_ns if p.exists() else 0
    p.write_text(text, encoding="utf-8")
    if p.stat().st_mtime_ns == before:
        os.utime(p, ns=(before + 1_000_000, before + 1_000_000))


def cells(t) -> list[list[str]]:
    return [[t.item(r, c).text() for c in range(t.columnCount())] for r in range(t.rowCount())]


# --------------------------------------------------------------------------- Sitzung


def test_session_roundtrip(make_win, notes, tmp_path, boxes):
    vid = tmp_path / "cs2_001.mkv"
    vid.write_bytes(b"kein echtes video")
    out = tmp_path / "ziel"
    out.mkdir()
    w = make_win()
    w.add_notes([notes])
    w.add_videos([vid])
    w.free_text.setPlainText("cs2_009:\n0:01 0:02 frei\n")
    w.out_dir.setText(str(out))
    w.opt_buffer.setValue(2.5)
    w.opt_exact.setChecked(True)
    w.opt_maybe.setChecked(False)
    w.opt_fast.setChecked(True)
    w.opt_fallback.setCurrentIndex(w.opt_fallback.findData("next_keyframe"))
    w.include_starred.setChecked(True)
    w.auto_reload.setChecked(False)
    w.only_loaded.setChecked(False)
    w.set_clip_column_visible(8, False)   # „Hinweis“ ausblenden
    w.parse_and_assign()
    w.tabs.setCurrentIndex(4)
    w.move(37, 41)
    assert w.save_session()

    w2 = make_win()
    geo = []
    w2.restoreGeometry = lambda data: geo.append(bytes(data)) or True
    missing = w2.restore_session()
    assert missing == [] and not boxes
    assert geo == [bytes(w.saveGeometry())]          # Fenstergröße/-position (offscreen wird sie begrenzt)
    assert w2.videos == [vid]
    assert [w2.notes_list.item(i).text() for i in range(w2.notes_list.count())] == [str(notes)]
    assert w2.free_text.toPlainText().startswith("cs2_009:")
    assert w2.out_dir.text() == str(out)
    assert w2.opt_buffer.value() == 2.5 and w2.opt_exact.isChecked() and not w2.opt_maybe.isChecked()
    assert w2.include_starred.isChecked() and not w2.auto_reload.isChecked()
    o = w2.cut_options()
    assert o.fast and o.keyframe_fallback == "next_keyframe"
    assert len(w2.docs) == 2 and w2.clip_table.rowCount() == 4   # wieder eingelesen
    assert not w2.only_loaded.isChecked() and w2.clip_table.isColumnHidden(8)
    assert w2.clip_columns_state() == w.clip_columns_state()
    assert w2.tabs.currentIndex() == 4


def test_missing_files_reported_friendly(make_win, notes, tmp_path, boxes):
    other = tmp_path / "weg.txt"
    other.write_text(NOTES, encoding="utf-8")
    w = make_win()
    w.add_notes([notes, other])
    w.out_dir.setText(str(tmp_path / "gibts_nicht"))
    w.parse_and_assign()
    w.save_session()
    other.unlink()

    w2 = make_win()
    missing = w2.restore_session()
    assert str(other) in missing and any("Zielordner" in m for m in missing)
    assert w2.notes_list.count() == 1 and w2.out_dir.text() == ""
    assert len(boxes) == 1 and "Willkommen zurück" in boxes[0][1] and str(other) in boxes[0][2]
    assert len(w2.docs) == 1


def test_close_saves_session_and_option_off(make_win, notes):
    w = make_win()
    w.add_notes([notes])
    w.close()
    s = session.load()
    assert s and s.notes == [str(notes)]

    w2 = make_win()
    w2.remember_action.setChecked(False)
    w2.add_notes([notes])
    w2.close()
    assert session.load().empty
    w3 = make_win()                      # Einstellung bleibt, nichts wird geladen
    assert not w3.remember_action.isChecked() and w3.restore_session() == []


def test_new_session_clears(make_win, notes):
    w = make_win()
    w.add_notes([notes])
    w.parse_and_assign()
    w.new_session()
    assert w.notes_list.count() == 0 and not w.docs and w.clip_table.rowCount() == 0
    assert w.notes_watcher.files() == []
    assert session.load().empty


def test_broken_session_file_starts_empty(make_win):
    from cs2clipper.core import state
    state.state_dir().mkdir(parents=True, exist_ok=True)
    (state.state_dir() / session.SESSION_FILE).write_text("{kaputt", encoding="utf-8")
    assert session.load() is None
    assert make_win().restore_session() == []
    assert session.Session.from_json({"version": 1, "videos": [1, "a"], "manual": {"x": [1]}, "tab": "x"}).videos == ["a"]


# --------------------------------------------------------------------------- Live neu einlesen


def test_external_change_reloads_in_background(make_win, notes, qtbot):
    w = make_win()
    w.add_notes([notes])
    w.parse_and_assign()
    w.clip_table.selectRow(2)
    write(notes, NOTES.replace("dritter", "dritter geändert") + "0:09\t0:12\tvierter\n")
    qtbot.waitUntil(lambda: w.clip_table.rowCount() == 4, timeout=10000)   # über QFileSystemWatcher
    assert w.clip_table.item(2, 7).text() == "dritter geändert"
    assert w.clip_table.currentRow() == 2                                    # Auswahl bleibt
    assert "neu eingelesen" in w.statusBar().currentMessage()


def test_incremental_table_matches_full_fill(make_win, notes, qtbot):
    w = make_win()
    w.add_notes([notes])
    w.parse_and_assign()
    lines = NOTES.splitlines()
    lines.insert(1, "0:00\t0:01\tganz neu")                 # verschiebt alle Zeilennummern
    lines[-1] += " x"
    gen = w._parse_gen
    write(notes, "\n".join(lines) + "\n")
    w.notes_watcher.check_now()
    qtbot.waitUntil(lambda: w._parse_gen > gen and not w._reload_pending, timeout=10000)
    qtbot.waitUntil(lambda: w.clip_table.rowCount() == 4, timeout=10000)
    live = cells(w.clip_table)
    w._fill_clip_table()                                    # komplett neu zum Vergleich
    assert live == cells(w.clip_table)
    assert [r[9] for r in live] == ["2", "3", "4", "6"]
    from PySide6.QtCore import Qt
    assert w.clip_table.item(3, 0).data(Qt.UserRole) == (str(notes), 6)   # Ziel für Bearbeiten/Player stimmt


def test_own_save_and_same_content_do_not_reload(make_win, tmp_path, qtbot):
    p = tmp_path / "n.txt"
    p.write_text("cs2:003:\n0:01\t0:02\ta\n", encoding="utf-8")
    w = make_win()
    w.add_notes([p])
    w.parse_and_assign()
    w.apply_all_fixes()
    gen = w._parse_gen
    w.save_fixes()                                          # App schreibt selbst
    assert p.read_text(encoding="utf-8").startswith("cs2_003:")
    assert w.notes_watcher.check_now() == []
    write(p, p.read_text(encoding="utf-8"))                 # gleicher Inhalt, neue Zeit
    assert w.notes_watcher.check_now() == []
    qtbot.wait(200)
    assert w._parse_gen == gen


def test_dirty_file_not_overwritten_by_reload(make_win, tmp_path, qtbot):
    p = tmp_path / "n.txt"
    p.write_text("cs2:003:\n0:01\t0:02\ta\n", encoding="utf-8")
    w = make_win()
    w.add_notes([p])
    w.parse_and_assign()
    w.apply_all_fixes()                                     # ungespeicherte Korrektur
    write(p, "cs2:003:\n0:01\t0:02\tb\n")
    assert w.notes_watcher.check_now() == [str(p)]
    qtbot.wait(200)
    assert w.docs[0].lines[0] == "cs2_003:"                 # Korrektur bleibt
    assert "ungespeicherte Korrekturen" in w.statusBar().currentMessage()


def test_atomic_replace_and_toggle(make_win, notes, qtbot):
    w = make_win()
    w.add_notes([notes])
    w.parse_and_assign()
    w.auto_reload.setChecked(False)
    tmp = notes.with_name("notizen.txt.tmp")
    tmp.write_text(NOTES + "0:20\t0:25\tfünfter\n", encoding="utf-8")
    replace_retry(tmp, notes)                               # wie viele Editoren speichern
    qtbot.wait(300)
    assert w.clip_table.rowCount() == 3                     # ausgeschaltet: nichts passiert
    w.auto_reload.setChecked(True)                          # beim Einschalten nachholen
    qtbot.waitUntil(lambda: w.clip_table.rowCount() == 4, timeout=10000)
    assert str(notes) in w.notes_watcher._fs.files()       # ersetzte Datei wird weiter beobachtet


def test_player_keeps_video_on_reload(make_win, notes, qtbot, video_dir):
    w = make_win()
    w.add_notes([notes])
    w.add_videos([video_dir / "cs2_001.mkv"])
    qtbot.waitUntil(lambda: len(w.infos) == 1, timeout=20000)
    w.parse_and_assign()
    w.open_in_player(0)
    src = w.player.player.source()
    assert w.player.clip_list.count() == 2
    write(notes, NOTES.replace("0:05\t0:07\tzweiter", "0:05\t0:08\tzweiter\n0:09\t0:10\tdazu"))
    w.notes_watcher.check_now()
    qtbot.waitUntil(lambda: w.player.clip_list.count() == 3, timeout=10000)
    assert w.player.player.source() == src
    assert w.player.group is w.assignments[0].chosen


def test_watcher_speed_big_file(tmp_path, qtbot):
    """22.000 Zeilen: unveränderte Datei prüfen kostet fast nichts (nur stat)."""
    from cs2clipper.gui.notes_watch import NotesWatcher
    p = tmp_path / "gross.txt"
    p.write_text("".join(f"cs2_{i:03d}:\n" + "0:01\t0:02\tx\n" * 40 for i in range(540)), encoding="utf-8")
    nw = NotesWatcher()
    nw.set_files([str(p)])
    t = time.perf_counter()
    for _ in range(100):
        assert nw.check_now() == []
    assert (time.perf_counter() - t) / 100 < 0.01
