"""Oberfläche bleibt nach Bearbeiten, Neu-Einlesen und Umsortieren in sich stimmig."""
import os
from pathlib import Path

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtWidgets import QMessageBox

from cs2clipper.core import state
from cs2clipper.gui import backend
from cs2clipper.gui.main_window import MainWindow
from cs2clipper.gui.player import ClipTimeline, Marker

NOTES = """cs2_001:
0:01\t0:03\terster
0:05\t0:07\tzweiter
cs2_002:
0:02\t0:04\tdritter
"""


@pytest.fixture
def win(qtbot, monkeypatch, tmp_path):
    """Fenster mit zwei „Videos“ (Länge vorgegeben, kein ffprobe nötig) und eingelesener Notizdatei."""
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: QMessageBox.Ok)
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: QMessageBox.Ok)
    monkeypatch.setattr(backend, "probe", lambda p: backend.MediaInfo(Path(p), 60.0, 1))
    w = MainWindow()
    qtbot.addWidget(w)
    w.show()
    return w


def setup(win, qtbot, tmp_path, text=NOTES, names=("cs2_001", "cs2_002")):
    notes = tmp_path / "notizen.txt"
    notes.write_text(text, encoding="utf-8")
    vids = [tmp_path / f"{n}.mkv" for n in names]
    for v in vids:
        v.write_bytes(b"x")
    win.add_videos(vids)
    qtbot.waitUntil(lambda: len(win.infos) == len(vids), timeout=10000)
    qtbot.wait(20)
    win.add_notes([notes])
    win.parse_and_assign()
    return notes, vids


def edit_in_player(win, row=0, clip=0):
    win.open_in_player(row)
    win.player.set_edit_mode(True)
    win.player.select_row(clip)
    return win.player


def test_assignment_survives_external_change_after_player_edit(win, qtbot, tmp_path):
    notes, _ = setup(win, qtbot, tmp_path)
    p = edit_in_player(win)
    p.nudge("end", 1)                                       # 0:01–0:04, Gruppenlänge bleibt gleich
    text = notes.read_text(encoding="utf-8").replace("dritter", "dritter, von außen")
    notes.write_text(text, encoding="utf-8")
    later = notes.stat().st_mtime_ns + 5_000_000
    os.utime(notes, ns=(later, later))
    assert win.notes_watcher.check_now() == [str(notes)]
    qtbot.waitUntil(lambda: any("von außen" in c.comment for g in win.all_groups() for c in g.clips), timeout=5000)
    groups = win.all_groups()
    assert [a.chosen for a in win.assignments] == groups
    assert all(a.chosen is g for a, g in zip(win.assignments, groups))


def test_assignment_box_uses_edited_clips(win, qtbot, tmp_path):
    setup(win, qtbot, tmp_path)
    p = edit_in_player(win)
    p.nudge("end", 1)
    box = win.assign_table.cellWidget(0, 3)
    current = box.currentIndex()
    box.setCurrentIndex(0)                                  # keine
    box.setCurrentIndex(current)                            # und wieder die Gruppe
    assert win.assignments[0].chosen is win.all_groups()[0]
    assert win.assignments[0].chosen.clips[0].end == 4


def test_player_shows_current_group_after_fix_and_choice(win, qtbot, tmp_path):
    notes, _ = setup(win, qtbot, tmp_path)
    p = edit_in_player(win)
    win.edit_line(win.docs[0], 2, "0:02\t0:03\tgeändert")   # Korrektur in Tab 2
    assert p.group is win.all_groups()[0] and p.clip_list.item(0).text().endswith("geändert")
    win.save_fixes()
    p.select_row(0)
    p.nudge("end", 1)                                       # Bearbeiten geht weiter
    assert "0:02\t0:04\tgeändert" in notes.read_text(encoding="utf-8")
    box = win.assign_table.cellWidget(0, 3)
    box.setCurrentIndex(0)
    assert p.group is None and p.clip_list.count() == 0


def test_removed_video_is_unloaded_from_player(win, qtbot, tmp_path):
    setup(win, qtbot, tmp_path)
    p = edit_in_player(win)
    win.video_list.item(0).setSelected(True)
    win.remove_videos()
    assert p.source is None and p.group is None and p.player.source().isEmpty()


def test_free_text_typed_after_reading_is_not_overwritten(win, qtbot, tmp_path):
    win.free_text.setPlainText("cs2_001:\n0:01\t0:03\terster\n")
    v = tmp_path / "cs2_001.mkv"
    v.write_bytes(b"x")
    win.add_videos([v])
    qtbot.waitUntil(lambda: len(win.infos) == 1, timeout=10000)
    win.parse_and_assign()
    p = edit_in_player(win)
    p.nudge("end", 1)
    assert "0:01\t0:04\terster" in win.free_text.toPlainText()
    win.free_text.setPlainText(win.free_text.toPlainText() + "\n0:10\t0:12\tnachgetragen")
    p.nudge("end", 1)
    win.edit_line(win.docs[0], 2, "0:01\t0:09\tanders")
    assert "nachgetragen" in win.free_text.toPlainText()
    win.parse_and_assign()
    assert win.docs[0].clip_count == 2


def test_failed_reading_keeps_unsaved_corrections(win, qtbot, tmp_path):
    notes, _ = setup(win, qtbot, tmp_path)
    win.edit_line(win.docs[0], 2, "0:02\t0:03\tgeändert")
    win.notes_list.clear()
    win.parse_and_assign()                                  # keine Notizen: nichts eingelesen
    assert win.dirty == {str(notes)} and win.save_btn.isEnabled()
    win.add_notes([notes])
    win.parse_and_assign()
    assert not win.dirty and not win.save_btn.isEnabled()


def test_player_edit_also_saves_open_corrections(win, qtbot, tmp_path):
    notes, _ = setup(win, qtbot, tmp_path)
    win.edit_line(win.docs[0], 5, "0:02\t0:04\tkorrigiert")
    p = edit_in_player(win)
    p.nudge("end", 1)
    text = notes.read_text(encoding="utf-8")
    assert "korrigiert" in text and "0:01\t0:04\terster" in text
    assert not win.dirty and not win.save_btn.isEnabled()


def test_manual_choice_of_section_with_double_name_stays(win, qtbot, tmp_path):
    text = "cs2_001:\n0:01\t0:03\terster\ncs2_001:\n0:05\t0:07\tzweiter Abschnitt\n"
    setup(win, qtbot, tmp_path, text, names=("cs2_001",))
    first, second = win.all_groups()
    for want in (first, second):
        box = win.assign_table.cellWidget(0, 3)
        box.setCurrentIndex(next(i for i in range(box.count()) if box.itemData(i) is want))
        win._reassign()
        assert win.assignments[0].chosen is want
    # auch über das Merken der Sitzung hinweg
    from cs2clipper.gui import session
    s = session.Session.from_json(win.capture_session().to_json())
    assert s.manual == {str(win.videos[0]): [str(tmp_path / "notizen.txt"), "cs2_001", "1"]}


def test_manual_choice_is_no_longer_marked_ambiguous(win, qtbot, tmp_path):
    setup(win, qtbot, tmp_path)
    win._choose(0, win.all_groups()[1])
    win._reassign()
    a = win.assignments[0]
    assert a.chosen is win.all_groups()[1] and not a.ambiguous and not a.warnings


def test_same_video_twice_in_one_drop(win, qtbot, tmp_path):
    v = tmp_path / "cs2_001.mkv"
    v.write_bytes(b"x")
    win.add_dropped([tmp_path, v])
    assert win.videos == [v] and win.video_list.count() == 1


def test_cut_list_notices_clips_deleted_outside(win, qtbot, tmp_path):
    setup(win, qtbot, tmp_path)
    outs = [j.output for j in win.selected_jobs()]
    for o in outs:
        o.parent.mkdir(parents=True, exist_ok=True)
        o.write_bytes(b"x")
    win.tabs.setCurrentIndex(4)
    assert win.selected_jobs() == [] and not win.cut_btn.isEnabled()
    win.tabs.setCurrentIndex(3)
    outs[0].unlink()
    win.tabs.setCurrentIndex(4)
    assert [j.output for j in win.selected_jobs()] == [outs[0]] and win.cut_btn.isEnabled()


def test_cut_list_is_current_after_player_edit(win, qtbot, tmp_path):
    setup(win, qtbot, tmp_path)
    p = edit_in_player(win)
    p.nudge("end", 1)
    assert [j.clip.end for j in win.selected_jobs()] == [4, 7, 4]
    win.tabs.setCurrentIndex(4)
    assert win.cut_table.item(0, 4).text() == "0:04"


def test_keyframe_tip_after_reencoding(win):
    win.opt_vegas.setChecked(False)
    group = backend.parse_text("cs2_001:\n0:01\t0:03\n").groups[0]
    from cs2clipper.core import cutting
    job = cutting.plan_group(group, Path("/x/cs2_001.mkv"), cutting.CutOptions()).jobs[0]
    win._cut_job_done("neu", "/x/a.mkv  (neu kodiert, damit der Clip genau am Start beginnt – beim reinen Kopieren "
                             "hätte er 5.0 s zu früh angefangen (dort ist in der Aufnahme kein Keyframe))", job)
    win._cut_finished({"neu": 1, "vorhanden": 0, "fehler": 0, "abgebrochen": 0})
    assert "Keyframe-Intervall" in win.log.toPlainText()


def test_close_while_checking_many_videos(qtbot, monkeypatch, tmp_path):
    """Schließen wartet nicht, bis alle Videos geprüft sind (und lässt keinen Thread zurück)."""
    import time
    seen = []

    def slow(p):
        seen.append(p)
        time.sleep(0.05)
        return backend.MediaInfo(Path(p), 60.0, 1)

    monkeypatch.setattr(backend, "probe", slow)
    w = MainWindow()
    qtbot.addWidget(w)
    vids = [tmp_path / f"v{i}.mkv" for i in range(400)]
    w.add_videos(vids)
    qtbot.waitUntil(lambda: bool(seen), timeout=5000)
    t0 = time.monotonic()
    w.close()
    assert time.monotonic() - t0 < 2 and len(seen) < 100


def test_drag_cannot_turn_clip_around(qtbot):
    t = ClipTimeline()
    qtbot.addWidget(t)
    t.resize(408, 50)
    t.set_duration(100)
    t.set_markers([Marker(10, 20, "a")])
    t.show()
    with qtbot.waitSignal(t.markerEdited) as sig:
        qtbot.mousePress(t, Qt.LeftButton, pos=QPoint(int(t.x_for(20)), 25))
        qtbot.mouseMove(t, QPoint(int(t.x_for(3)), 25))
        qtbot.mouseRelease(t, Qt.LeftButton, pos=QPoint(int(t.x_for(3)), 25))
    assert sig.args == [0, 10.0, 11.0]


def test_nudge_stops_before_turning_clip_around(win, qtbot, tmp_path):
    notes, _ = setup(win, qtbot, tmp_path)
    p = edit_in_player(win)
    for _ in range(5):
        p.nudge("start", 1)
    assert (p.selected_clip().start, p.selected_clip().end) == (2, 3)
    assert "0:02\t0:03\terster" in notes.read_text(encoding="utf-8")


def test_tiktok_editor_opens_once_per_clip(win, qtbot, tmp_path, monkeypatch):
    from cs2clipper.gui import tiktok_editor
    monkeypatch.setattr(tiktok_editor, "video_props",
                        lambda *a: tiktok_editor.tiktok.VideoProps(60, 1920, 1080, 60, 1))
    monkeypatch.setattr(tiktok_editor.tiktok, "preview_frame", lambda *a, **k: b"")
    setup(win, qtbot, tmp_path)
    g = win.all_groups()[0]
    a, b = win.open_tiktok((g, g.clips[0])), win.open_tiktok((g, g.clips[0]))
    other = win.open_tiktok((g, g.clips[1]))
    assert a is b and other is not a
    a.close()
    other.close()


def test_tiktok_settings_saved_once_after_dragging(qtbot, monkeypatch, tmp_path):
    from cs2clipper.gui import tiktok_editor
    monkeypatch.setattr(tiktok_editor, "video_props",
                        lambda *a: tiktok_editor.tiktok.VideoProps(60, 1920, 1080, 60, 1))
    monkeypatch.setattr(tiktok_editor.tiktok, "preview_frame", lambda *a, **k: b"")
    group = backend.parse_text("cs2_001:\n0:01\t0:03\n").groups[0]
    from cs2clipper.core import cutting
    job = cutting.plan_group(group, tmp_path / "cs2_001.mkv", cutting.CutOptions()).jobs[0]
    ed = tiktok_editor.TikTokEditor(job, ffmpeg="ffmpeg")
    qtbot.addWidget(ed)
    writes = []
    real = state.write_json
    monkeypatch.setattr(state, "write_json", lambda n, d: writes.append(n) or real(n, d))
    for v in range(100, 160):
        ed.zoom.setValue(v)
    assert len(writes) <= 1
    ed.close()
    assert tiktok_editor.load_settings().framing.zoom == pytest.approx(1.59)
