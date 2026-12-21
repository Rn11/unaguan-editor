"""Clips im Player bearbeiten, neue Clips eintragen, Vielleicht-Clips sichten, VEGAS-Liste."""
import os
from pathlib import Path

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtWidgets import QInputDialog, QMessageBox

from cs2clipper.gui.main_window import MainWindow
from cs2clipper.gui.player import ClipTimeline, Marker, PlayerWidget

from .test_window import load


@pytest.fixture
def win(qtbot, monkeypatch):
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: QMessageBox.Ok)
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: QMessageBox.Ok)
    w = MainWindow()
    qtbot.addWidget(w)
    w.show()
    return w


def open_video(win, name, edit=True):
    row = [a.video.name for a in win.assignments].index(name)
    win.open_in_player(row)
    win.player.set_edit_mode(edit)
    return win.player


def backups(notes_file: Path):
    return sorted(notes_file.parent.glob(notes_file.stem + ".backup-*"))


def test_nudge_and_set_bounds_write_file_with_one_backup(win, qtbot, video_dir, notes_file):
    load(win, qtbot, video_dir, notes_file)
    p = open_video(win, "cs2_002.mkv")
    original = notes_file.read_text(encoding="utf-8")
    p.clip_list.setCurrentRow(0)                       # 0:02 0:04~ lustig
    p.nudge("start", -1)
    assert "0:01\t0:04~\tlustig" in notes_file.read_text(encoding="utf-8")
    assert p.selected_clip().start == 1 and p.clip_list.currentRow() == 0
    p.seek(6)
    p.set_selected_bound("end")
    assert "0:01\t0:06~\tlustig" in notes_file.read_text(encoding="utf-8")
    (b,) = backups(notes_file)                         # nur eine Sicherung pro Sitzung
    assert b.read_text(encoding="utf-8") == original
    # die Zuordnung zeigt auf die neu eingelesene Gruppe
    a = next(a for a in win.assignments if a.video.name == "cs2_002.mkv")
    assert a.chosen is p.group and a.chosen.clips[0].end == 6
    win.undo_edit()
    win.undo_edit()
    assert notes_file.read_text(encoding="utf-8") == original
    assert p.selected_clip().start == 2


def test_drag_marker_edge_emits_edit(qtbot):
    t = ClipTimeline()
    qtbot.addWidget(t)
    t.resize(408, 50)
    t.set_duration(100)
    t.set_markers([Marker(10, 20, "a"), Marker(50, 60, "b")])
    t.show()
    with qtbot.waitSignal(t.markerEdited) as sig:
        qtbot.mousePress(t, Qt.LeftButton, pos=QPoint(int(t.x_for(20)), 25))
        qtbot.mouseMove(t, QPoint(int(t.x_for(30)), 25))
        qtbot.mouseRelease(t, Qt.LeftButton, pos=QPoint(int(t.x_for(30)), 25))
    i, start, end = sig.args
    assert i == 0 and start == 10 and end == pytest.approx(30, abs=1)
    # Zoom ändert die Abbildung, Kanten bleiben greifbar
    t.zoom_to(50, 60, 5)
    assert t.x_for(45) == pytest.approx(4, abs=1) and t.edge_at(t.x_for(60)) == (1, "end")
    t.reset_zoom()
    assert t.view is None


def test_window_drag_writes_notes(win, qtbot, video_dir, notes_file):
    load(win, qtbot, video_dir, notes_file)
    p = open_video(win, "cs2_002.mkv")
    p.timeline.markerEdited.emit(1, 5.0, 8.0)          # [0:05 0:07] -> Ende 0:08
    assert "[0:05\t0:08]\tvielleicht" in notes_file.read_text(encoding="utf-8")


def test_create_clip_with_keys(win, qtbot, video_dir, notes_file, monkeypatch):
    load(win, qtbot, video_dir, notes_file)
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: ("neuer Clip", True))
    p = open_video(win, "cs2_002.mkv")
    p.mark_out()                                       # ohne Start: nur Hinweis
    assert "Erst mit I" in p.status.text()
    p.seek(3)
    p.mark_in()
    assert p.timeline.pending_start == 3
    p.seek(5)
    p.mark_out()
    text = notes_file.read_text(encoding="utf-8").splitlines()
    i = text.index("0:03\t0:05\tneuer Clip")
    assert text[i - 1].startswith("0:02") and text[i + 1].startswith("[0:05")
    assert [c.start for c in p.group.clips] == [2, 3, 5, 9]
    assert p.selected_clip().comment == "neuer Clip"
    # Abbrechen im Dialog trägt nichts ein
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: ("", False))
    p.mark_in()
    p.seek(7)
    p.mark_out()
    assert len(p.group.clips) == 4


def test_review_maybe_clips(win, qtbot, video_dir, notes_file):
    notes_file.write_text(notes_file.read_text(encoding="utf-8").replace("0:01\t0:02\tdrei", "[0:01\t0:02]\tdrei"),
                          encoding="utf-8")
    load(win, qtbot, video_dir, notes_file, videos=("cs2_001", "cs2_002", "cs2_003"))
    win.review("start")
    p = win.player
    assert p.review_active and "Clip 2" in p.review_lbl.text()
    first_video = p.source.name
    assert first_video == "cs2_002.mkv"
    win.review("ja")                                   # [0:05 0:07] behalten
    assert "\n0:05\t0:07\tvielleicht" in notes_file.read_text(encoding="utf-8")
    # [0:09 0:06] verdreht – auch vielleicht
    assert "verdreht" in p.review_lbl.text()
    win.review("nein")
    assert "x[0:09 0:06]\tverdreht" in notes_file.read_text(encoding="utf-8")
    assert p.source.name == "cs2_003.mkv"              # nächstes Video automatisch
    win.review("weiter")                               # später
    assert not p.review_active and "1 auf später" in p.review_lbl.text()
    assert len(backups(notes_file)) == 1
    # Rückgängig nimmt die letzte Entscheidung zurück
    win.undo_edit()
    assert "\n[0:09 0:06]\tverdreht" in notes_file.read_text(encoding="utf-8")
    # aussortierte Clips werden nie geschnitten
    win.review("start")
    win.review("nein")
    plan = win.current_plan()
    assert all(not j.clip.rejected for j in plan.jobs)
    assert not any(j.clip.comment == "verdreht" for j in plan.jobs)


def test_external_change_blocks_autosave(win, qtbot, video_dir, notes_file):
    load(win, qtbot, video_dir, notes_file)
    p = open_video(win, "cs2_002.mkv")
    notes_file.write_text(notes_file.read_text(encoding="utf-8") + "neu von außen\n", encoding="utf-8")
    later = notes_file.stat().st_mtime_ns + 10**9
    os.utime(notes_file, ns=(later, later))
    p.clip_list.setCurrentRow(0)
    p.nudge("start", -1)
    assert notes_file.read_text(encoding="utf-8").endswith("neu von außen\n")
    assert p.selected_clip().start == 2                # nicht übernommen


def test_vegas_lists_after_cut_and_original(win, qtbot, video_dir, notes_file, tmp_path):
    load(win, qtbot, video_dir, notes_file)
    win.out_dir.setText(str(tmp_path / "out"))
    orig = win.write_vegas("original")
    assert {p.name for p in orig} == {"cs2_002_vegas_original.txt", "cs2_002_vegas_original_mit_vielleicht.txt"}
    win.start_cut()
    qtbot.waitUntil(lambda: win.cut_worker is None, timeout=60000)
    edl = tmp_path / "out" / "cs2_002" / "cs2_002_vegas.txt"
    assert edl.exists(), win.log.toPlainText()
    content = edl.read_text(encoding="cp1252")
    assert "cs2_002_00-00-02_lustig" in content and "VIDEO" in content and "AUDIO" in content
    assert "VEGAS-Importliste" in win.log.toPlainText()


def test_vegas_list_after_cut_does_not_measure_in_window_thread(win, qtbot, video_dir, notes_file, tmp_path,
                                                                 monkeypatch):
    """Das Messen der Clipdateien (ffprobe) ließ die Oberfläche bei vielen Clips lange einfrieren."""
    import threading

    from cs2clipper.core import cutting
    load(win, qtbot, video_dir, notes_file)
    win.out_dir.setText(str(tmp_path / "out"))
    win.start_cut()
    qtbot.waitUntil(lambda: win.cut_worker is None, timeout=60000)
    cutting._offset_cache.clear()           # wie nach einem Neustart: vorhandene Clips sind noch nicht vermessen
    threads = []
    real = cutting._measure_offset
    monkeypatch.setattr(cutting, "_measure_offset", lambda *a: threads.append(threading.current_thread()) or real(*a))
    monkeypatch.setattr(win, "ask_recut", lambda n: "version")
    win.hide_done.setChecked(False)
    win.set_cut_selection("alle")
    win.start_cut()
    qtbot.waitUntil(lambda: win.cut_worker is None, timeout=60000)
    assert "VEGAS-Importliste" in win.log.toPlainText()
    assert threads and threading.main_thread() not in threads


def test_keyboard_shortcuts(win, qtbot, video_dir, notes_file):
    load(win, qtbot, video_dir, notes_file)
    p = open_video(win, "cs2_002.mkv")
    win.activateWindow()
    p.clip_list.setFocus()
    p.clip_list.setCurrentRow(0)
    qtbot.keyClick(p.clip_list, Qt.Key_Right, Qt.ShiftModifier)     # Start +1 s
    assert "0:03\t0:04~\tlustig" in notes_file.read_text(encoding="utf-8")
    qtbot.keyClick(p.clip_list, Qt.Key_Z, Qt.ControlModifier)       # rückgängig
    assert "0:02\t0:04~\tlustig" in notes_file.read_text(encoding="utf-8")
    win.review("start")
    qtbot.keyClick(p.clip_list, Qt.Key_J)
    assert "\n0:05\t0:07\tvielleicht" in notes_file.read_text(encoding="utf-8")


def test_edit_mode_off_by_default_blocks_all_edits(win, qtbot, video_dir, notes_file):
    load(win, qtbot, video_dir, notes_file)
    p = open_video(win, "cs2_002.mkv", edit=False)
    fresh = PlayerWidget()
    qtbot.addWidget(fresh)
    assert not fresh.edit_mode and not fresh.edit_box.isChecked()   # Standard: aus
    assert not p.edit_box.isChecked() and not p.timeline.editable
    assert not p.btn_set_start.isVisibleTo(p) and not p.btn_undo.isVisibleTo(p)
    original = notes_file.read_text(encoding="utf-8")
    win.activateWindow()
    p.clip_list.setFocus()
    p.clip_list.setCurrentRow(0)
    qtbot.keyClick(p.clip_list, Qt.Key_Right, Qt.ShiftModifier)     # Start +1 s – gesperrt
    qtbot.keyClick(p.clip_list, Qt.Key_I)
    assert p.timeline.pending_start is None
    p.nudge("end", 1)
    p.seek(6)
    p.set_selected_bound("end")
    p.mark_in()
    p.timeline.markerEdited.emit(0, 1.0, 8.0)                       # Ziehen in der Zeitleiste
    assert p.clip_list.currentRow() == 0 and p.group.clips[0].end == 4
    assert notes_file.read_text(encoding="utf-8") == original
    assert "Bearbeiten ist aus" in p.status.text()
    assert not backups(notes_file)
    # Kanten lassen sich ohne Edit-Modus nicht greifen
    p.timeline.resize(408, 50)
    assert p.timeline.edge_at(p.timeline.x_for(4)) is not None
    with qtbot.assertNotEmitted(p.timeline.markerEdited):
        qtbot.mousePress(p.timeline, Qt.LeftButton, pos=QPoint(int(p.timeline.x_for(4)), 25))
        qtbot.mouseMove(p.timeline, QPoint(int(p.timeline.x_for(8)), 25))
        qtbot.mouseRelease(p.timeline, Qt.LeftButton, pos=QPoint(int(p.timeline.x_for(8)), 25))
    # Strg+E schaltet ein, dann wirkt dieselbe Taste
    qtbot.keyClick(p.clip_list, Qt.Key_E, Qt.ControlModifier)
    assert p.edit_mode and p.timeline.editable and p.btn_set_start.isVisibleTo(p)
    p.clip_list.setCurrentRow(0)
    qtbot.keyClick(p.clip_list, Qt.Key_Right, Qt.ShiftModifier)
    assert "0:03\t0:04~\tlustig" in notes_file.read_text(encoding="utf-8")


def test_review_switches_edit_mode_on_and_jn_need_it(win, qtbot, video_dir, notes_file):
    load(win, qtbot, video_dir, notes_file)
    p = open_video(win, "cs2_002.mkv", edit=False)
    win.review("start")
    assert p.edit_mode and p.review_active and "Bearbeiten" in win.statusBar().currentMessage()
    p.set_edit_mode(False)
    original = notes_file.read_text(encoding="utf-8")
    win.review("ja")
    assert notes_file.read_text(encoding="utf-8") == original and p.review_active
    assert not p.btn_yes.isEnabled()
    p.set_edit_mode(True)
    win.review("ja")
    assert "\n0:05\t0:07\tvielleicht" in notes_file.read_text(encoding="utf-8")


def test_next_and_previous_clip(win, qtbot, video_dir, notes_file):
    load(win, qtbot, video_dir, notes_file)
    p = open_video(win, "cs2_002.mkv", edit=False)     # Clips ab 0:02, 0:05, 0:09 (0:09–0:06 verdreht)
    starts = sorted(min(c.start, c.end) for c in p.group.clips)
    p.seek(0)
    seen = []
    for _ in starts:
        p.next_clip()
        seen.append(p.position())
        assert min(p.selected_clip().start, p.selected_clip().end) == p.position()
    assert seen == starts
    p.next_clip()                                      # am Ende: bleibt stehen
    assert p.position() == starts[-1] and "Kein weiterer" in p.status.text()
    p.prev_clip()                                      # Clip vor dem aktuellen (0.9.0)
    assert p.position() == starts[-2]
    p.seek(starts[-2] + 0.5)                           # mitten im Clip -> direkt der davor
    p.prev_clip()
    assert p.position() == starts[-3]
    p.prev_clip()
    assert "Kein früherer" in p.status.text()
    p.seek(4.8)                                        # zwischen 0:04 (Ende Clip 1) und 0:05
    p.prev_clip()
    assert p.position() == 2
    p.seek(5.5)                                        # „Clip von vorn“ (R)
    p.restart_clip()
    assert p.position() == 5 and p.selected_clip().start == 5
    # Tasten Bild ab/auf
    win.activateWindow()
    p.clip_list.setFocus()
    p.seek(0)
    qtbot.keyClick(p.clip_list, Qt.Key_PageDown)
    assert p.position() == starts[0]
    qtbot.keyClick(p.clip_list, Qt.Key_PageDown)
    qtbot.keyClick(p.clip_list, Qt.Key_PageUp)
    assert p.position() == starts[0]


def test_clip_end_pauses_and_shows_banner(win, qtbot, video_dir, notes_file):
    load(win, qtbot, video_dir, notes_file)
    p = open_video(win, "cs2_002.mkv", edit=False)     # Clip 1: 0:02–0:04
    assert p.pause_box.isChecked()                     # Standard: am Clipende anhalten
    assert p.check_clip_end(3.0, 3.6, True) is None
    assert p.check_clip_end(3.8, 4.1, False) is None   # nicht beim Springen/Stehen
    assert p.check_clip_end(5.0, 9.0, True) is None    # großer Sprung zählt nicht
    assert p.check_clip_end(3.8, 4.1, True) == 0
    assert p.end_lbl.isVisibleTo(p) and "Clip 1 ist zu Ende" in p.end_lbl.text()
    assert "angehalten" in p.end_lbl.text()
    p.pause_box.setChecked(False)
    from cs2clipper.core import state
    assert state.get_setting("player_pause_at_clip_end") is False
    assert p.check_clip_end(6.9, 7.2, True) == 1
    assert "angehalten" not in p.end_lbl.text()


def test_list_arrows_jump_to_clip(win, qtbot, video_dir, notes_file):
    load(win, qtbot, video_dir, notes_file)
    p = open_video(win, "cs2_002.mkv", edit=False)
    p.seek(0)
    p.clip_list.setCurrentRow(1)                       # wie Pfeiltaste in der Liste
    assert p.position() == 5
    win.activateWindow()
    p.clip_list.setFocus()
    qtbot.keyClick(p.clip_list, Qt.Key_Up)
    assert p.position() == 2
    qtbot.keyClick(p.clip_list, Qt.Key_Down)
    assert p.position() == 5
