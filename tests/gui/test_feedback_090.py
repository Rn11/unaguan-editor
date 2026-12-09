"""Nutzer-Feedback zu 0.8.0 (umgesetzt in 0.9.0): Clip-Auswahl beim Schneiden, erneut schneiden,
Ordner öffnen, zuletzt benutzte Ordner, Tastenkürzel-Legende."""
from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFileDialog, QMessageBox

from cs2clipper.core import state
from cs2clipper.gui import folders, hotkeys
from cs2clipper.gui.main_window import MainWindow
from cs2clipper.gui.player import PlayerWidget


@pytest.fixture
def win(qtbot, monkeypatch):
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: QMessageBox.Ok)
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: QMessageBox.Ok)
    w = MainWindow()
    qtbot.addWidget(w)
    w.show()
    return w


def load(win, qtbot, video_dir, notes_file, tmp_path):
    win.add_notes([notes_file])
    videos = ("cs2_001", "cs2_002")
    win.add_videos([video_dir / f"{v}.mkv" for v in videos])
    qtbot.waitUntil(lambda: len(win.infos) == len(videos), timeout=20000)
    win.parse_and_assign()
    win.out_dir.setText(str(tmp_path / "out"))


def run_cut(win, qtbot):
    win.start_cut()
    qtbot.waitUntil(lambda: win.cut_worker is None, timeout=60000)
    return win.log.toPlainText()


def checked(win):
    return [(j.group.name, j.clip.comment) for j in win.selected_jobs()]


def test_select_single_clips_hide_done_and_recut(win, qtbot, video_dir, notes_file, tmp_path, monkeypatch):
    load(win, qtbot, video_dir, notes_file, tmp_path)
    assert checked(win) == [("cs2_002", "lustig"), ("cs2_002", "vielleicht")]   # Stern-Video nicht
    # nur einen Clip schneiden (Rechtsklick „Nur diesen Clip schneiden“)
    group = next(a.chosen for a in win.assignments if a.chosen and a.chosen.name == "cs2_002")
    assert win.cut_only([(group, group.clips[0])]) == 1
    assert win.tabs.currentIndex() == 4 and checked(win) == [("cs2_002", "lustig")]
    log = run_cut(win, qtbot)
    assert "Fertig: 1 neu" in log, log
    out = tmp_path / "out" / "cs2_002"
    assert len(list(out.glob("*.mkv"))) == 1
    assert folders.last_prompt and folders.last_prompt[0] == "Schneiden fertig" and folders.last_prompt[1] == out
    # danach: fertiger Clip ausgeblendet, der andere angehakt
    assert win.cut_table.rowCount() == 1 and checked(win) == [("cs2_002", "vielleicht")]
    assert "1 schon vorhanden (ausgeblendet)" in win.plan_lbl.text()
    win.hide_done.setChecked(False)
    assert win.cut_table.rowCount() == 2
    done_row = next(r for r in range(2) if win.cut_table.item(r, 5).text() == "lustig")
    assert "geschnitten" in win.cut_table.item(done_row, 6).text()
    assert win.cut_table.item(done_row, 0).checkState() == Qt.Unchecked
    # Lars: beide Keyframe-Varianten testen -> fertigen Clip noch einmal als neue Fassung
    win.set_cut_selection("keine")
    win.cut_table.item(done_row, 0).setCheckState(Qt.Checked)
    assert checked(win) == [("cs2_002", "lustig")] and "noch einmal" in win.plan_lbl.text()
    win.opt_fallback.setCurrentIndex(1)
    asked = []
    monkeypatch.setattr(win, "ask_recut", lambda n: asked.append(n) or "version")
    log = run_cut(win, qtbot)
    assert asked == [1] and "Fertig: 1 neu" in log, log
    names = sorted(p.name for p in out.glob("*.mkv"))
    assert len(names) == 2 and any("_fassung2" in n for n in names), names
    # und noch einmal überschreiben
    win.hide_done.setChecked(False)
    row = next(r for r in range(win.cut_table.rowCount()) if win.cut_table.item(r, 5).text() == "lustig")
    win.set_cut_selection("keine")
    win.cut_table.item(row, 0).setCheckState(Qt.Checked)
    monkeypatch.setattr(win, "ask_recut", lambda n: "overwrite")
    log = run_cut(win, qtbot)
    assert "Fertig: 1 neu" in log and len(list(out.glob("*.mkv"))) == 2, log
    # Abbrechen schneidet nichts
    win.set_cut_selection("alle")
    monkeypatch.setattr(win, "ask_recut", lambda n: None)
    win.start_cut()
    assert win.cut_worker is None


def test_discord_mark_and_open_folder_prompt(win, qtbot, video_dir, notes_file, tmp_path):
    load(win, qtbot, video_dir, notes_file, tmp_path)
    group = next(a.chosen for a in win.assignments if a.chosen and a.chosen.name == "cs2_002")
    folders.last_prompt = None
    assert win.export_discord([(group, group.clips[0])])
    qtbot.waitUntil(lambda: win.cut_worker is None, timeout=60000)
    assert folders.last_prompt[0] == "Discord-Export fertig"
    assert folders.last_prompt[1] == tmp_path / "out" / "cs2_002" / "discord"
    row = next(r for r in range(win.cut_table.rowCount()) if win.cut_table.item(r, 5).text() == "lustig")
    assert win.cut_table.item(row, 6).text() == "Discord"
    folders.opened.clear()
    win.cut_open_btn.click()
    assert folders.opened and folders.opened[-1].is_dir()


def test_vegas_button_asks_to_open_folder(win, qtbot, video_dir, notes_file, tmp_path):
    load(win, qtbot, video_dir, notes_file, tmp_path)
    folders.last_prompt = None
    win.vegas_orig_btn.click()
    assert folders.last_prompt and folders.last_prompt[0] == "VEGAS-Liste fertig"


def test_remembers_last_folders(win, tmp_path, monkeypatch):
    vids = tmp_path / "aufnahmen"
    vids.mkdir()
    seen = []

    def fake_open(_parent, _title, start, *_a, **_k):
        seen.append(start)
        return [str(vids / "cs2_001.mkv")], ""

    monkeypatch.setattr(QFileDialog, "getOpenFileNames", fake_open)
    monkeypatch.setattr(win, "add_videos", lambda paths: None)
    monkeypatch.setattr(win, "add_notes", lambda paths: None)
    win.add_videos_dialog()
    win.add_videos_dialog()
    assert seen == ["", str(vids)] and state.get_setting("last_video_dir") == str(vids)
    win.add_notes_dialog()
    assert seen[-1] == "" and state.get_setting("last_notes_dir") == str(vids)
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda _p, _t, start="": seen.append(start) or "")
    win.add_folder_dialog()
    assert seen[-1] == str(vids)
    state.set_setting("last_video_dir", str(tmp_path / "gibts_nicht"))
    assert win.last_dir("last_video_dir") == ""


def test_hotkey_legend_covers_player_keys(win, qtbot):
    p = PlayerWidget()
    qtbot.addWidget(p)
    keys = {k for _a, k, _w, _e in hotkeys.LEGEND}
    for key in p.shortcuts:
        assert key in hotkeys.PLAYER_KEYS, f"Taste {key} fehlt in der Legende (gui/hotkeys.py)"
        assert hotkeys.PLAYER_KEYS[key] in keys
    edit_keys = {hotkeys.PLAYER_KEYS[k] for k in PlayerWidget.EDIT_KEYS}
    for _a, key, _w, edit in hotkeys.LEGEND:
        if key in edit_keys and key not in ("S",):
            assert edit, key
    dlg = win.show_hotkeys()
    assert dlg.isVisible() and win.hotkeys_action.shortcut().toString() == "F1"
    dlg.close()
    md = hotkeys.legend_markdown()
    wiki = (Path(__file__).resolve().parents[2] / "docs" / "wiki" / "Bedienungsanleitung.md").read_text("utf-8")
    assert md in wiki, "Wiki-Tabelle der Tastenkürzel veraltet: hotkeys.legend_markdown() einfügen"
