"""Stabilität: lange Sitzungen, Änderungen von außen im falschen Moment, kaputter Zustand, Beenden."""
import json
import os
import subprocess
import sys
import textwrap
import threading
from pathlib import Path

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtWidgets import QInputDialog, QMessageBox

from cs2clipper.core import state
from cs2clipper.gui import backend, notes_watch, session
from cs2clipper.gui.main_window import MainWindow, line_mapper
from cs2clipper.gui.player import ClipTimeline, Marker

NOTES = """cs2_001:
0:01\t0:03\terster
[0:04\t0:05]\tzweiter
[0:06\t0:08]\tdritter
cs2_002:
0:02\t0:04\tvierter
"""


@pytest.fixture
def notes(tmp_path):
    p = tmp_path / "notizen.txt"
    p.write_text(NOTES, encoding="utf-8")
    return p


@pytest.fixture
def warnings(monkeypatch):
    seen = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: seen.append(a[2]) or QMessageBox.Ok)
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: seen.append(a[2]) or QMessageBox.Ok)
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
    return seen


@pytest.fixture
def win(qtbot, notes, tmp_path, warnings):
    """Fenster mit zwei (nicht abspielbaren) Videos, erstes Video im Player, Edit-Modus an."""
    w = MainWindow()
    qtbot.addWidget(w)
    w.notes_watcher._timer.setInterval(30)
    w.show()
    vids = [tmp_path / f"cs2_00{i}.mkv" for i in (1, 2)]
    for v in vids:
        v.write_bytes(b"kein echtes video")
    w.add_videos(vids)
    qtbot.waitUntil(lambda: len(w.infos) == 2, timeout=20000)
    w.add_notes([notes])
    w.parse_and_assign()
    w.open_in_player(0)
    w.player.set_edit_mode(True)
    return w


def write(p: Path, text: str) -> None:
    before = p.stat().st_mtime_ns
    p.write_text(text, encoding="utf-8")
    later = max(p.stat().st_mtime_ns, before + 10_000_000)
    os.utime(p, ns=(later, later))


def reload(win, qtbot, notes, text):
    write(notes, text)
    win.notes_watcher.check_now()
    qtbot.waitUntil(lambda: win.docs[0].lines == text.splitlines(), timeout=10000)   # Windows schreibt \r\n


# --------------------------------------------------------------------------- Änderungen von außen


def test_new_timestamp_alone_does_not_block_saving(win, notes, warnings):
    """Nextcloud & Co. setzen nur die Änderungszeit neu, der Inhalt ist gleich."""
    later = notes.stat().st_mtime_ns + 10**9
    os.utime(notes, ns=(later, later))
    win.player.clip_list.setCurrentRow(0)
    win.player.nudge("end", 1)
    assert not warnings
    assert "0:01\t0:04\terster" in notes.read_text(encoding="utf-8")


def test_selection_follows_clip_after_external_insert(win, qtbot, notes):
    win.player.clip_list.setCurrentRow(1)
    reload(win, qtbot, notes, NOTES.replace("cs2_001:\n", "cs2_001:\n0:00\t0:01\tneu davor\n"))
    assert win.player.selected_clip().comment == "zweiter"
    assert win.player.timeline.selected == win.player.clip_list.currentRow() == 2
    win.player.nudge("end", 1)
    assert "[0:04\t0:06]\tzweiter" in notes.read_text(encoding="utf-8")


def test_selection_cleared_when_clip_is_gone(win, qtbot, notes):
    win.player.clip_list.setCurrentRow(1)
    before = NOTES.replace("[0:04\t0:05]\tzweiter\n", "")
    reload(win, qtbot, notes, before)
    assert win.player.selected_clip() is None and win.player.timeline.selected == -1
    win.player.nudge("end", 1)                          # ändert keinen fremden Clip
    assert notes.read_text(encoding="utf-8") == before


def test_review_decision_hits_shown_clip_after_insert(win, notes, monkeypatch):
    """Beim Sichten einen neuen Clip davor eintragen: J gilt weiter dem gezeigten Clip."""
    win.review("start")
    win.review("weiter")                                # „zweiter“ auf später, „dritter“ wird gezeigt
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: ("eingefügt", True))
    win.create_clip(2, 3)
    win.review("ja")
    txt = notes.read_text(encoding="utf-8")
    assert "0:06\t0:08\tdritter" in txt and "[0:06" not in txt
    assert "[0:04\t0:05]\tzweiter" in txt
    assert not win.player.review_active                 # „zweiter“ bleibt auf später


def test_review_moves_on_when_shown_clip_was_deleted_outside(win, qtbot, notes):
    win.review("start")
    reload(win, qtbot, notes, NOTES.replace("[0:04\t0:05]\tzweiter\n", ""))
    assert win.player.review_active and win.player.selected_clip().comment == "dritter"


def test_line_mapper():
    m = line_mapper(["a", "b", "c", "d"], ["a", "neu", "b", "c", "d"])
    assert [m(i) for i in (1, 2, 3, 4)] == [1, 3, 4, 5]
    m = line_mapper(["a", "b", "c", "d"], ["a", "B", "c", "d"])
    assert [m(i) for i in (1, 2, 3, 4)] == [1, 2, 3, 4]
    m = line_mapper(["a", "b", "c", "d"], ["x", "c", "y", "d", "z"])
    assert [m(i) for i in (1, 2, 3, 4)] == [None, None, 2, 4]


@pytest.mark.parametrize("what", ["neuer Clip", "Zeile"])
def test_reload_while_dialog_is_open(win, qtbot, notes, monkeypatch, what):
    """Der Eingabedialog lässt die Oberfläche weiterlaufen, dabei kann neu eingelesen werden."""
    outside = NOTES.replace("cs2_001:\n", "cs2_001:\nNotiz von außen\n")

    def dialog(*a, **k):
        reload(win, qtbot, notes, outside)
        return "eingetippt", True
    monkeypatch.setattr(QInputDialog, "getText", dialog)
    if what == "Zeile":
        win.edit_line(win.docs[0], 2)
        assert win.docs[0].lines == outside.splitlines()            # nicht die falsche Zeile ersetzt
        assert "Nicht geändert" in win.statusBar().currentMessage()
    else:
        win.create_clip(9, 10)
        txt = notes.read_text(encoding="utf-8")
        assert "0:09\t0:10\teingetippt" in txt and "Notiz von außen" in txt


def test_locked_notes_file_is_read_later(win, qtbot, notes, monkeypatch):
    """Editor/Virenscanner hält die Datei noch: später noch einmal versuchen, ohne neue Meldung."""
    monkeypatch.setattr(notes_watch, "RETRY_MS", (30,) * 6)
    real, fails = backend.parse_file, []

    def parse(path):
        if len(fails) < 2:
            fails.append(path)
            raise PermissionError(13, "gesperrt")
        return real(path)
    monkeypatch.setattr(backend, "parse_file", parse)
    text = NOTES + "0:09\t0:10\tfünfter\n"
    reload(win, qtbot, notes, text)
    assert len(fails) == 2


def test_missing_notes_file_comes_back(win, qtbot, notes, monkeypatch):
    monkeypatch.setattr(notes_watch, "RETRY_MS", (30,) * 50)
    told = []
    win.notes_watcher.missing.connect(told.append)
    win.notes_watcher._fs.blockSignals(True)            # keine zweite Meldung vom System
    notes.unlink()
    win.notes_watcher.check_now()
    qtbot.wait(100)
    assert len(told) == 1                               # nur einmal melden
    text = NOTES + "0:09\t0:10\tfünfter\n"
    notes.write_text(text, encoding="utf-8")
    qtbot.waitUntil(lambda: win.docs[0].lines == text.splitlines(), timeout=10000)   # Windows schreibt \r\n


def test_parse_worker_always_finishes(monkeypatch):
    monkeypatch.setattr(backend, "parse_file", lambda p: 1 / 0)
    got = []
    w = notes_watch.ParseWorker(["x.txt"], 7)
    w.finished.connect(lambda *a: got.append(a))
    w.run()
    assert got and got[0][0] == 7 and got[0][1] == []


def test_undo_keeps_only_changed_lines(win, notes):
    p = win.player
    p.clip_list.setCurrentRow(0)
    p.nudge("end", 1)
    win.undo_stack.clear()
    states = [notes.read_text(encoding="utf-8")]
    for _ in range(3):
        p.nudge("end", 1)
        states.append(notes.read_text(encoding="utf-8"))
    win._edit_doc(win.docs[0], [*win.docs[0].lines, "Notiz am Ende"], "neue Zeile")
    assert all(len(st.old) + len(st.new) <= 2 for st in win.undo_stack)
    for want in reversed(states):
        win.undo_edit()
        assert notes.read_text(encoding="utf-8") == want
    assert not win.undo_stack


# --------------------------------------------------------------------------- Player


def test_edit_mode_off_while_dragging_restores_clip(qtbot):
    t = ClipTimeline()
    qtbot.addWidget(t)
    t.resize(1008, 46)
    t.set_duration(100)
    t.set_markers([Marker(20, 40, "a")])
    qtbot.mousePress(t, Qt.LeftButton, pos=QPoint(int(t.x_for(40)), 20))
    qtbot.mouseMove(t, QPoint(int(t.x_for(60)), 20))
    assert t.markers[0].end == 60
    t.set_editable(False)
    assert (t.markers[0].start, t.markers[0].end) == (20, 40)


def test_next_video_does_not_inherit_length_or_message(win):
    p = win.player
    p.timeline.set_duration(5000)
    p.end_lbl.setVisible(True)
    win.open_in_player(1)
    assert p.timeline.duration == 0 and not p.end_lbl.isVisibleTo(p)


def test_jump_is_forgotten_when_other_video_is_opened(win, qtbot, video_dir, notes):
    win.add_videos([video_dir / "cs2_003.mkv", video_dir / "aufnahme_unbekannt.mkv"])
    qtbot.waitUntil(lambda: len(win.infos) == 4 and len(win.assignments) == 4, timeout=20000)
    p = win.player
    win.assignments[2].chosen = win.assignments[0].chosen
    win.assignments[0].chosen = None
    assert win.show_in_player_row(win.clip_table, 2)    # springt, sobald cs2_003 geladen ist
    assert p.source.name == "cs2_003.mkv"
    p.video_box.setCurrentIndex(3)                      # vorher schon anderes Video gewählt
    qtbot.waitUntil(lambda: p.player.duration() > 0, timeout=20000)
    qtbot.wait(100)
    assert p.position() < 1


# --------------------------------------------------------------------------- Zustand


def test_session_is_saved_while_running(win, notes):
    assert session.load() is None or session.load().empty
    win.autosave_session()                              # läuft per Timer alle 30 s
    s = session.load()
    assert s.notes == [str(notes)] and len(s.videos) == 2 and s.parsed
    path = state.state_dir() / session.SESSION_FILE
    path.unlink()
    win.autosave_session()
    assert not path.exists()                            # nichts geändert, nichts geschrieben
    win.opt_buffer.setValue(4)
    win.autosave_session()
    assert session.load().options["buffer"] == 4


GARBAGE = [None, True, -1, 10**400, 1e308, float("nan"), float("inf"), "ü\ud800", "", [], [None], [[1], "a"], {}, {"a": 1}]


@pytest.mark.parametrize("name", ["session.json", "settings.json", "known_clips.json", "cut_times.json", "zooms.json"])
def test_garbage_in_state_files_never_stops_the_start(qtbot, name, warnings):
    """Jedes Feld einmal durch jeden Unsinn ersetzen; das Fenster muss trotzdem aufgehen."""
    fields = {
        "session.json": ["videos", "notes", "free_text", "out_dir", "options", "manual", "geometry", "tab", "parsed",
                         "options.buffer", "options.clip_columns", "options.clip_columns.order",
                         "options.clip_columns.hidden", "options.fallback", "manual.x"],
        "settings.json": ["remember_session", "player_pause_at_clip_end", "discord_mb", "last_video_dir",
                          "zoom_bereiche", "zoom_dauer"],
        "known_clips.json": ["clips"], "cut_times.json": ["files", "files.x", "zooms", "zooms.x"],
        "zooms.json": ["videos", "videos.x"],
    }[name]
    state.state_dir().mkdir(parents=True, exist_ok=True)
    for f in fields:
        for g in GARBAGE:
            data = {"version": 1}
            d = data
            *parents, last = f.split(".")
            for k in parents:
                d = d.setdefault(k, {})
            d[last] = g
            (state.state_dir() / name).write_text(json.dumps(data), encoding="utf-8")
            w = MainWindow()
            try:
                w.show_and_restore()
                w.last_dir("last_video_dir")
            except Exception as e:
                raise AssertionError(f"{name}: {f} = {g!r}") from e
            finally:
                w._session_timer.stop()
                w.deleteLater()


def test_settings_survive_a_locked_file(monkeypatch):
    state.set_setting("a", 1)
    real = Path.read_bytes

    def locked(self, *a, **k):
        if self.name == state.SETTINGS_FILE:
            raise PermissionError(13, "gesperrt")
        return real(self, *a, **k)
    monkeypatch.setattr(Path, "read_bytes", locked)
    assert state.set_setting("b", 2) is False           # nicht mit {"b": 2} alles andere löschen
    monkeypatch.setattr(Path, "read_bytes", real)
    assert state.get_setting("a") == 1


def test_unwritable_text_does_not_raise():
    assert state.write_json("x.json", {"pfad": "kaputt\ud800"}) is False


def test_unexpected_error_is_logged_and_shown(win, monkeypatch):
    import faulthandler
    monkeypatch.setattr(faulthandler, "enable", lambda **k: None)
    monkeypatch.setattr(sys, "excepthook", sys.excepthook)
    monkeypatch.setattr(threading, "excepthook", threading.excepthook)
    monkeypatch.setattr(sys, "stderr", None)            # wie in der .exe ohne Konsole
    path = state.setup_logging()
    try:
        state.install_crash_log(win.report_unexpected)
        for _ in range(10):
            try:
                raise ValueError("Testfehler")
            except ValueError:
                sys.excepthook(*sys.exc_info())
        assert path.read_text(encoding="utf-8").count("ValueError: Testfehler") == 3   # flutet das Log nicht
        assert "Testfehler" in win.statusBar().currentMessage()
    finally:
        for h in [h for h in state.log.handlers if getattr(h, "_cs2clipper", False)]:
            state.log.removeHandler(h)
            h.close()
        if state._crash_file:
            state._crash_file.close()
            state._crash_file = None


# --------------------------------------------------------------------------- Beenden


def test_nothing_new_starts_after_closing(win, tmp_path):
    """Der letzte Clip wird fertig, während das Fenster zugeht: kein Discord-Export mehr anfangen."""
    started = []
    win._start_discord = lambda *a, **k: started.append(a)
    win.close()
    f = tmp_path / "clip.mkv"
    f.write_bytes(b"x")
    win._discord_after = [type("Job", (), {"output": f})()]
    win._discord_overwrite = False
    win._cut_finished({"neu": 1, "vorhanden": 0, "fehler": 0, "abgebrochen": 0})
    assert not started
    win._start_worker(backend)                          # auch keine Threads mehr, auf die niemand wartet
    win.notes_watcher._poke()
    assert not win.notes_watcher._timer.isActive() and not win.hanging_threads()


def test_exit_with_hanging_probe_is_clean(tmp_path):
    """ffprobe hängt (z. B. Netzlaufwerk weg): Beenden darf nicht hart abstürzen."""
    code = textwrap.dedent("""
        import sys, time
        from PySide6.QtCore import QTimer
        from cs2clipper.gui import app, backend, main_window
        backend.probe = lambda p: time.sleep(60)
        real = main_window.QDeadlineTimer
        main_window.QDeadlineTimer = lambda ms: real(200)      # sonst 5 s
        def later():
            from PySide6.QtWidgets import QApplication
            w = next(w for w in QApplication.topLevelWidgets() if isinstance(w, main_window.MainWindow))
            w.add_videos([main_window.Path("weg.mkv")])
            QTimer.singleShot(200, w.close)
        orig = main_window.MainWindow.show
        main_window.MainWindow.show = lambda self: (orig(self), QTimer.singleShot(0, later))
        sys.exit(app.main(["x"]))
    """)
    env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "CS2CLIPPER_STATE_DIR": str(tmp_path / "s"),
           "CS2CLIPPER_NO_UPDATE_CHECK": "1"}
    r = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, timeout=50,
                       cwd=Path(__file__).parents[2])
    assert r.returncode == 0, r.stderr[-2000:]
