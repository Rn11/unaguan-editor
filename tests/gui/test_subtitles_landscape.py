"""Untertitel im Querformat: Editor, eigene Schrift, mehrere Clips auf einmal."""
import shutil

from PySide6.QtWidgets import QFileDialog

from cs2clipper.core import subtitles, tiktok, whisper
from cs2clipper.core.compress import video_props
from cs2clipper.gui import tiktok_editor

from .test_window import load, win  # noqa: F401 - Fixture


def _prepare(win, qtbot, video_dir, notes_file, tmp_path):  # noqa: F811
    load(win, qtbot, video_dir, notes_file)
    win.out_dir.setText(str(tmp_path / "out"))
    group = next(a.chosen for a in win.assignments if a.chosen and a.chosen.name == "cs2_002")
    return [(group, c) for c in group.clips[:2]]


def test_editor_landscape_font_and_export(win, qtbot, video_dir, notes_file, tmp_path, monkeypatch):  # noqa: F811
    pick = _prepare(win, qtbot, video_dir, notes_file, tmp_path)[0]
    ed = win.open_tiktok(pick, tiktok.QUER)
    qtbot.waitUntil(lambda: getattr(ed, "_pixmap", None) is not None, timeout=20000)
    assert ed._pixmap.width() > ed._pixmap.height() and not ed.tabs.isTabVisible(0)
    assert ed.preset.currentText() == tiktok.DEFAULT_PRESET_QUER
    ed.export()                                     # ohne Text: nur ein Hinweis
    assert ed._job_worker is None and not ed.out.exists()

    font = tmp_path / "Eigene.ttf"
    shutil.copy(tiktok.FONTS_DIR / "Bangers-Regular.ttf", font)
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *a, **k: (str(font), ""))
    monkeypatch.setitem(tiktok.FONTS, "Bangers", "x")
    monkeypatch.delitem(tiktok.FONTS, "Bangers")
    ed.load_font_file()
    assert "Bangers" in ed.font.currentData() and "(eigene)" in ed.font.currentText()
    assert ed.preset.currentText() == "Eigener Stil"

    ed._set_words(subtitles.spread_words("was für ein clutch", 0, 1.5))
    ed.export()
    qtbot.waitUntil(lambda: ed._job_worker is None, timeout=60000)
    assert ed.out.parent.name == "untertitel" and ed.out.exists(), ed.status.text()
    p = video_props(ed.out, shutil.which("ffprobe"))
    assert (p.width, p.height, p.audio_streams) == (160, 90, 2)
    ed.close()
    # Einstellungen getrennt vom Hochformat, Text gemeinsam
    assert "Bangers" in tiktok_editor.load_settings(tiktok.QUER).style.font
    assert tiktok_editor.load_settings().style == tiktok.SubStyle()
    assert [w.text for w in tiktok_editor.load_job_words(ed.job)[0]] == ["was", "für", "ein", "clutch"]


def test_missing_font_is_shown(win, qtbot, video_dir, notes_file, tmp_path):  # noqa: F811
    s = tiktok.TikTokSettings.default(tiktok.QUER)
    s.style.font = "Weg Schrift"
    tiktok_editor.save_settings(s)
    ed = win.open_tiktok(_prepare(win, qtbot, video_dir, notes_file, tmp_path)[0], tiktok.QUER)
    assert ed.font.currentText() == "Weg Schrift (Datei fehlt)" and ed.current_settings().style.font == "Weg Schrift"
    qtbot.waitUntil(lambda: not ed.busy, timeout=20000)
    ed.close()


def test_batch_keeps_corrections_and_skips_silence(win, qtbot, video_dir, notes_file, tmp_path,  # noqa: F811
                                                   monkeypatch):
    picks = _prepare(win, qtbot, video_dir, notes_file, tmp_path)
    monkeypatch.setattr(whisper, "missing_download_mb", lambda key: 0)
    calls = []

    def fake(src, *, start, **k):
        calls.append(start)
        return [subtitles.Word(0.1, 0.9, "Ace")] if len(calls) == 1 else []
    monkeypatch.setattr(whisper, "transcribe", fake)
    assert win.subtitle_clips(picks)
    qtbot.waitUntil(lambda: win.cut_worker is None, timeout=60000)
    outs = list((tmp_path / "out").rglob("untertitel/*.mp4"))
    assert len(calls) == 2 and len(outs) == 1, win.log.toPlainText()
    assert "1 ohne Sprache" in win.log.toPlainText()

    wf = tiktok_editor.words_file(outs[0])
    first = calls[0]
    clip_dur = win.open_tiktok(picks[0], tiktok.QUER).job.duration
    win._tiktok_editors[-1].close()
    subtitles.save_words(wf, [subtitles.Word(0.1, 0.9, "Korrigiert")], first, clip_dur)
    assert win.subtitle_clips(picks[:1])
    qtbot.waitUntil(lambda: win.cut_worker is None, timeout=60000)
    assert len(calls) == 2                          # nichts neu erkannt
    assert "Korrigiert" in outs[0].with_suffix(".srt").read_text(encoding="utf-8")


def test_color_selected_lines(win, qtbot, video_dir, notes_file, tmp_path):  # noqa: F811
    ed = win.open_tiktok(_prepare(win, qtbot, video_dir, notes_file, tmp_path)[0], tiktok.QUER)
    ed._set_words(subtitles.spread_words("Der steht da. Kobe! Weiter gehts.", 0, 1.8))
    assert ed.cues.rowCount() == 3
    ed.look.setCurrentIndex(ed.look.findData("kobe"))
    ed._look_chosen()                               # nichts markiert: nichts ändern
    assert all(not w.look for w in ed.words)
    ed.cues.selectRow(1)
    ed.look.setCurrentIndex(ed.look.findData("kobe"))
    ed._look_chosen()
    assert [w.text for w in ed.words if w.look == "kobe"] == ["Kobe!"]
    ed.cues.item(1, 1).setText("KOBE jetzt!")       # Farbe bleibt beim Korrigieren
    assert [w.text for w in tiktok_editor.load_job_words(ed.job)[0] if w.look == "kobe"] == ["KOBE", "jetzt!"]
    ed.cues.selectRow(1)
    assert ed.look.currentData() == "kobe"
    ed.line_pos.setCurrentIndex(ed.line_pos.findData("rechts"))
    ed._line_pos_chosen()                           # Farbe und Position nacheinander, Markierung bleibt
    assert [(w.look, w.pos) for w in ed.words if w.pos] == [("kobe", "rechts")] * 2
    assert "[Rechts]" in ed.cues.item(1, 0).text() and ed.cues.selectedIndexes()
    ed._pos_preset("rechts")
    st = ed.current_settings().style
    assert (st.side, st.pos_y, st.font) == ("rechts", 0.5, "Verdana") and ed.preset.currentText() == "Eigener Stil"
    qtbot.waitUntil(lambda: not ed.busy, timeout=20000)
    ed.close()
