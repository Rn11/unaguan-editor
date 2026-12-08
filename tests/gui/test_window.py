from pathlib import Path

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtWidgets import QComboBox, QMessageBox

from cs2clipper.gui import backend, main_window
from cs2clipper.gui.main_window import BG_ERROR, MainWindow
from cs2clipper.gui.player import ClipTimeline, Marker


@pytest.fixture
def win(qtbot, monkeypatch):
    # Rückfragen in Tests automatisch mit "Ja" beantworten, Hinweise nicht blockieren lassen
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: QMessageBox.Ok)
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: QMessageBox.Ok)
    w = MainWindow()
    qtbot.addWidget(w)
    w.show()
    return w


def load(win, qtbot, video_dir, notes_file, videos=("cs2_001", "cs2_002", "aufnahme_unbekannt")):
    win.add_notes([notes_file])
    win.add_videos([video_dir / f"{v}.mkv" for v in videos])
    qtbot.waitUntil(lambda: len(win.infos) == len(videos), timeout=20000)
    win.parse_and_assign()


def test_timestamps_table_and_highlight(win, qtbot, notes_file):
    win.add_notes([notes_file])
    win.parse_and_assign()
    assert win.tabs.currentIndex() == 1
    assert win.clip_table.rowCount() == 6
    assert win.summary.text().startswith("4 Videoabschnitte, 6 Clips")
    bad = [r for r in range(win.clip_table.rowCount())
           if win.clip_table.item(r, 0).background().color() == BG_ERROR]
    assert len(bad) == 1 and win.clip_table.item(bad[0], 7).text() == "verdreht"
    win.only_problems.setChecked(True)
    assert 1 <= win.clip_table.rowCount() < 6
    assert win.issue_table.rowCount() >= 2


def test_freetext_fix_applies_into_textfield(win):
    win.free_text.setPlainText("cs2:009:\n0:01 0:02 a\n")
    win.parse_and_assign()
    assert any(i.fix for d in win.docs for i in d.issues)
    win.apply_all_fixes()
    assert win.free_text.toPlainText().startswith("cs2_009:")
    assert not win.dirty


def test_file_fix_saved_with_backup(win, notes_file):
    win.add_notes([notes_file])
    win.parse_and_assign()
    before = notes_file.read_text(encoding="utf-8")
    win.issue_table.selectRow(next(r for r in range(win.issue_table.rowCount())
                                   if win.issue_table.item(r, 0).data(Qt.UserRole).fix))
    win.apply_selected_fix()
    assert win.dirty and win.save_btn.isEnabled()
    assert notes_file.read_text(encoding="utf-8") == before, "erst beim Speichern schreiben"
    backups = win.save_fixes()
    assert len(backups) == 1 and backups[0].read_text(encoding="utf-8") == before
    assert notes_file.read_text(encoding="utf-8") != before
    assert not win.dirty


def test_assignment_and_manual_choice(win, qtbot, video_dir, notes_file):
    load(win, qtbot, video_dir, notes_file)
    names = {a.video.name: (a.chosen.name if a.chosen else None) for a in win.assignments}
    assert names == {"cs2_001.mkv": "cs2_001", "cs2_002.mkv": "cs2_002", "aufnahme_unbekannt.mkv": None}
    row = [a.video.name for a in win.assignments].index("aufnahme_unbekannt.mkv")
    assert win.assign_table.item(row, 0).background().color() == BG_ERROR
    box: QComboBox = win.assign_table.cellWidget(row, 3)
    idx = next(i for i in range(box.count()) if box.itemData(i) and box.itemData(i).name == "cs2_003")
    box.setCurrentIndex(idx)
    assert win.assignments[row].chosen.name == "cs2_003"
    # manuelle Wahl übersteht Neuberechnung
    win._reassign()
    assert win.assignments[row].chosen.name == "cs2_003"


def test_player_loads_markers_and_seeks(win, qtbot, video_dir, notes_file):
    load(win, qtbot, video_dir, notes_file)
    row = [a.video.name for a in win.assignments].index("cs2_002.mkv")
    win.open_in_player(row)
    p = win.player
    assert win.tabs.currentWidget() is p
    assert len(p.timeline.markers) == 3
    assert p.timeline.markers[2].problem
    assert p.clip_list.count() == 3
    p.clip_list.setCurrentRow(1)
    p._on_clip_item(p.clip_list.item(1))
    assert p.timeline.position == 5


def test_timeline_click_on_marker(qtbot):
    t = ClipTimeline()
    qtbot.addWidget(t)
    t.resize(408, 50)
    t.set_duration(100)
    t.set_markers([Marker(10, 20, "a"), Marker(50, 60, "b", optional=True)])
    t.show()
    with qtbot.waitSignal(t.seekRequested) as sig:
        qtbot.mouseClick(t, Qt.LeftButton, pos=QPoint(int(t.x_for(55)), 25))
    assert sig.args == [50] and t.selected == 1
    with qtbot.waitSignal(t.seekRequested) as sig:
        qtbot.mouseClick(t, Qt.LeftButton, pos=QPoint(int(t.x_for(80)), 25))
    assert sig.args[0] == pytest.approx(80, abs=1)
    t.repaint()  # Zeichnen darf nicht abstürzen


def test_batch_cut_in_background(win, qtbot, video_dir, notes_file, tmp_path):
    load(win, qtbot, video_dir, notes_file)
    win.out_dir.setText(str(tmp_path / "out"))
    assert "Clips zu schneiden" in win.plan_lbl.text()
    win.include_starred.setChecked(True)
    plan = win.current_plan()
    assert {j.group.name for j in plan.jobs} == {"cs2_001", "cs2_002"}
    win.start_cut()
    assert not win.cut_btn.isEnabled() and win.cancel_btn.isEnabled()
    qtbot.waitUntil(lambda: win.cut_worker is None, timeout=60000)
    log = win.log.toPlainText()
    assert "Fertig: 3 neu, 0 schon vorhanden, 0 Fehler" in log, log
    assert any("_vielleicht" in p.name for p in (tmp_path / "out" / "cs2_002").iterdir())
    assert (tmp_path / "out" / "cs2_001").is_dir()
    assert win.progress.value() == 3
    # zweiter Lauf überspringt vorhandene
    assert "3 schon vorhanden" in win.plan_lbl.text()


def test_drop_adds_videos_folders_and_notes(win, qtbot, video_dir, notes_file, tmp_path):
    other = tmp_path / "bild.png"
    other.write_bytes(b"x")
    win.add_dropped([video_dir, notes_file, other])
    assert win.notes_list.count() == 1
    assert win.video_list.count() == 4
    assert "bild.png" in win.statusBar().currentMessage()
    qtbot.waitUntil(lambda: len(win.infos) == 4, timeout=20000)


def test_edit_line_by_hand(win, notes_file):
    win.add_notes([notes_file])
    win.parse_and_assign()
    doc = win.docs[0]
    line = next(c.line for g in doc.groups for c in g.clips if c.comment == "verdreht")
    assert win.edit_line(doc, line, "[0:06 0:09]\tverdreht")
    assert win.dirty
    c = next(c for d in win.docs for g in d.groups for c in g.clips if c.comment == "verdreht")
    assert c.valid and (c.start, c.end) == (6, 9)
    win.save_fixes()
    assert "[0:06 0:09]\tverdreht" in notes_file.read_text(encoding="utf-8")


def test_problem_jumps_to_player(win, qtbot, video_dir, notes_file):
    load(win, qtbot, video_dir, notes_file)
    r = next(r for r in range(win.clip_table.rowCount()) if win.clip_table.item(r, 7).text() == "lustig")
    assert win.show_in_player_row(win.clip_table, r)
    assert win.tabs.currentWidget() is win.player
    assert win.player.group.name == "cs2_002" and win.player.clip_list.currentRow() == 0
    # Gruppe ohne Video -> Hinweis statt Absturz
    assert not any(win.clip_table.item(r, 7).text() == "drei" for r in range(win.clip_table.rowCount()))
    win.only_loaded.setChecked(False)   # standardmäßig nur Clips zu geladenen Videos
    r = next(r for r in range(win.clip_table.rowCount()) if win.clip_table.item(r, 7).text() == "drei")
    assert not win.show_in_player_row(win.clip_table, r)
    assert "kein Video zugeordnet" in win.statusBar().currentMessage()


def test_broken_notes_file_and_video_shown_in_german(win, qtbot, tmp_path, monkeypatch):
    shown = []
    monkeypatch.setattr(QMessageBox, "warning", lambda _s, title, text, *a, **k: shown.append(text) or QMessageBox.Ok)
    bad = tmp_path / "video_statt_notiz.txt"
    bad.write_bytes(bytes(range(256)) * 20)
    win.add_notes([bad])
    win.free_text.setPlainText("leer:\n0:01 0:02 a\n")
    win.parse_and_assign()
    assert shown and "keine Textdatei" in shown[0]
    empty = tmp_path / "leer.mp4"
    empty.write_bytes(b"")
    win.add_videos([empty])
    qtbot.waitUntil(lambda: empty in win.infos, timeout=10000)
    assert win.infos[empty].broken
    assert "NICHT SCHNEIDBAR" in win.assign_table.item(0, 4).text()
    assert "0 Clips zu schneiden" in win.plan_lbl.text()


def test_export_single_clip_for_discord(win, qtbot, video_dir, notes_file, tmp_path):
    load(win, qtbot, video_dir, notes_file)
    win.out_dir.setText(str(tmp_path / "out"))
    group = next(a.chosen for a in win.assignments if a.chosen and a.chosen.name == "cs2_002")
    clip = group.clips[1]  # Vielleicht-Clip: landet trotzdem im gemeinsamen discord-Ordner
    assert win.export_discord([(group, clip)])
    qtbot.waitUntil(lambda: win.cut_worker is None, timeout=60000)
    log = win.log.toPlainText()
    assert "Discord-Export fertig: 1 Clip(s)" in log, log
    files = list((tmp_path / "out" / "cs2_002" / "discord").glob("*.mp4"))
    assert len(files) == 1 and files[0].stat().st_size < 20_000_000
    assert not (tmp_path / "out" / "cs2_002" / "vielleicht").exists()  # nur Discord, kein normaler Schnitt
    assert win.discord_btn.isEnabled() and win.discord_open_btn.isEnabled()
    # Tabelle: Auswahl + Knopf
    win.clip_table.clearSelection()
    win.export_selected_discord()
    assert "auswählen" in win.statusBar().currentMessage()


def test_cut_with_discord_option(win, qtbot, video_dir, notes_file, tmp_path):
    load(win, qtbot, video_dir, notes_file)
    win.out_dir.setText(str(tmp_path / "out"))
    win.opt_discord.setChecked(True)
    win.start_cut()
    qtbot.waitUntil(lambda: win.cut_worker is None and "Discord-Export fertig" in win.log.toPlainText(),
                    timeout=90000)
    n = len(win.current_plan().jobs) + win.current_plan().existing
    assert len(list((tmp_path / "out").rglob("discord/*.mp4"))) == n


def _contrast(a, b) -> float:
    def lum(c):
        ch = [x / 255 for x in (c.red(), c.green(), c.blue())]
        ch = [x / 12.92 if x <= 0.03928 else ((x + 0.055) / 1.055) ** 2.4 for x in ch]
        return 0.2126 * ch[0] + 0.7152 * ch[1] + 0.0722 * ch[2]
    hi, lo = sorted((lum(a), lum(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def test_colored_rows_readable_in_dark_theme(win, qtbot, video_dir, notes_file):
    """Gelbe/rote/blaue Zeilen müssen auch bei weißer Standardschrift (dunkles Design) lesbar sein."""
    from PySide6.QtGui import QColor, QPalette
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance()
    old = app.palette()
    dark = QPalette(old)
    dark.setColor(QPalette.Text, QColor(255, 255, 255))
    dark.setColor(QPalette.Base, QColor(32, 32, 32))
    app.setPalette(dark)
    try:
        load(win, qtbot, video_dir, notes_file)
        checked = 0
        for t in (win.issue_table, win.clip_table, win.assign_table):
            for r in range(t.rowCount()):
                for c in range(t.columnCount()):
                    it = t.item(r, c)
                    if it is None or it.background().style() == Qt.NoBrush:
                        continue
                    if it.background().color() == win._stripe_colors()[1]:
                        # Streifen je Video: aus der Palette abgeleitet, normale Schrift des Designs
                        assert _contrast(QColor(255, 255, 255), it.background().color()) >= 4.5
                        continue
                    fg = it.foreground()
                    assert fg.style() != Qt.NoBrush, (t, r, c, it.text())
                    assert _contrast(fg.color(), it.background().color()) >= 4.5
                    checked += 1
        assert checked > 0 and win.issue_table.rowCount() > 0
    finally:
        app.setPalette(old)


def test_timestamps_only_loaded_videos_striped_and_columns(win, qtbot, video_dir, notes_file):
    load(win, qtbot, video_dir, notes_file)
    t = win.clip_table
    videos = {t.item(r, 1).text().lstrip("* ") for r in range(t.rowCount())}
    loaded = {a.chosen.name for a in win.assignments if a.chosen is not None}
    assert videos == loaded                                     # nur Abschnitte mit Video
    assert "ausgeblendet" in win.summary.text()
    win.only_loaded.setChecked(False)
    assert len({t.item(r, 1).text() for r in range(t.rowCount())}) > len(loaded)
    # Videos abwechselnd hinterlegt: innerhalb eines Videos gleich, beim Wechsel anders
    plain = [r for r in range(t.rowCount()) if t.item(r, 2).background().color() not in
             (main_window.BG_ERROR, main_window.BG_WARN, main_window.BG_NEW, main_window.BG_HINT)]
    by_video = {}
    for r in plain:
        by_video.setdefault(t.item(r, 1).text(), set()).add(t.item(r, 2).background().style() != Qt.NoBrush)
    assert all(len(v) == 1 for v in by_video.values())
    assert {next(iter(v)) for v in by_video.values()} == {True, False}
    # „Quelle“ steht standardmäßig hinten, Spalten verschiebbar und ausblendbar
    h = t.horizontalHeader()
    assert h.sectionsMovable() and h.visualIndex(0) == h.count() - 1
    win.set_clip_column_visible(0, False)
    assert t.isColumnHidden(0)
    for i in range(1, h.count()):
        win.set_clip_column_visible(i, False)
    assert not t.isColumnHidden(h.count() - 1)                 # eine Spalte bleibt immer
    win.reset_clip_columns()
    assert not any(t.isColumnHidden(i) for i in range(h.count()))
