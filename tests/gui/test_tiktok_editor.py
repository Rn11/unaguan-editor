"""TikTok-Editor: öffnen, Ausschnitt/Stil ändern, SRT importieren, exportieren."""
import shutil

from PySide6.QtWidgets import QFileDialog

from cs2clipper.core import subtitles, whisper
from cs2clipper.core.compress import video_props
from cs2clipper.gui import tiktok_editor

from .test_window import load, win  # noqa: F401 - Fixture


def _open(win, qtbot, video_dir, notes_file, tmp_path):  # noqa: F811
    load(win, qtbot, video_dir, notes_file)
    win.out_dir.setText(str(tmp_path / "out"))
    group = next(a.chosen for a in win.assignments if a.chosen and a.chosen.name == "cs2_002")
    ed = win.open_tiktok((group, group.clips[0]))
    assert ed is not None
    qtbot.waitUntil(lambda: getattr(ed, "_pixmap", None) is not None, timeout=20000)
    return ed


def test_editor_preview_style_import_export(win, qtbot, video_dir, notes_file, tmp_path, monkeypatch):  # noqa: F811
    ed = _open(win, qtbot, video_dir, notes_file, tmp_path)
    assert ed.zoom.value() == 100                   # Standard: zuschneiden
    first = ed._pixmap.toImage()
    ed.zoom.setValue(0)                             # Balken
    qtbot.waitUntil(lambda: ed._pixmap.toImage() != first, timeout=20000)
    qtbot.waitUntil(lambda: tiktok_editor.load_settings().framing.zoom == 0, timeout=5000)   # gemerkt

    srt = tmp_path / "u.srt"
    srt.write_text("1\n00:00:00,000 --> 00:00:02,000\nwas für ein clutch\n", encoding="utf-8")
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *a, **k: (str(srt), ""))
    ed.import_srt()
    assert [w.text for w in ed.words] == ["was", "für", "ein", "clutch"]
    assert ed.cues.rowCount() >= 1 and ed.subs_on.isChecked()
    assert subtitles.load_words(tiktok_editor.words_file(ed.out))  # gespeichert

    ed.cues.item(0, 1).setText("das war ein")      # Text korrigieren, gleiche Wortzahl
    assert [w.text for w in ed.words][:3] == ["das", "war", "ein"] and len(ed.words) == 4

    ed.preset.setCurrentText("Hormozi")
    ed._preset_chosen()
    assert ed.font.currentData() == "Anton"
    ed.size.setValue(150)
    assert ed.preset.currentText() == "Eigener Stil"

    ed.export()
    qtbot.waitUntil(lambda: ed._job_worker is None, timeout=90000)
    assert ed.out.exists(), ed.status.text()
    p = video_props(ed.out, shutil.which("ffprobe"))
    assert (p.width, p.height) == (1080, 1920)
    ed.close()


def test_generate_without_download_permission_does_nothing(win, qtbot, video_dir, notes_file, tmp_path,  # noqa: F811
                                                            monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    ed = _open(win, qtbot, video_dir, notes_file, tmp_path)
    monkeypatch.setenv(whisper.ENV_DIR, str(tmp_path / "w"))
    monkeypatch.setattr(whisper, "find_cli", lambda: None)
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.No)
    ed.generate()
    assert ed._job_worker is None


def test_generate_uses_whisper_result(win, qtbot, video_dir, notes_file, tmp_path, monkeypatch):  # noqa: F811
    ed = _open(win, qtbot, video_dir, notes_file, tmp_path)
    monkeypatch.setattr(whisper, "missing_download_mb", lambda key: 0)
    monkeypatch.setattr(whisper, "transcribe", lambda *a, **k: [subtitles.Word(0.2, 0.6, "Ace"),
                                                                 subtitles.Word(0.6, 1.0, "gemacht")])
    ed.generate()
    qtbot.waitUntil(lambda: ed._job_worker is None, timeout=20000)
    assert [w.text for w in ed.words] == ["Ace", "gemacht"]
    assert "2 Wörter erkannt" in ed.status.text()


def test_info_once_and_online_ai_path(win, qtbot, video_dir, notes_file, tmp_path, monkeypatch):  # noqa: F811
    from PySide6.QtWidgets import QApplication, QMessageBox
    shown = []
    monkeypatch.setattr(QMessageBox, "information", lambda _s, title, text, *a, **k: shown.append(text))
    ed = _open(win, qtbot, video_dir, notes_file, tmp_path)
    ed.tabs.setCurrentIndex(1)
    ed.tabs.setCurrentIndex(0)
    ed.tabs.setCurrentIndex(1)
    assert len(shown) == 1 and "lokal" in shown[0].lower() and "Online-KI" in shown[0]
    ed.info_btn.click()
    assert len(shown) == 2

    ed._no_open = True
    ed.save_ai_audio()
    qtbot.waitUntil(lambda: ed._job_worker is None, timeout=30000)
    mp3 = ed._ai_audio_path()
    assert mp3.exists() and mp3.stat().st_size > 1000, ed.status.text()

    ed.copy_ai_prompt()
    prompt = QApplication.clipboard().text()
    assert "SRT" in prompt and "1 bis 3 Wörter" in prompt

    ed.ai_answer.setPlainText("Klar, hier:\n```srt\n1\n00:00:00,200 --> 00:00:00,900\nRush B\n\n"
                              "2\n00:00:01,000 --> 00:00:01,500\nlos!\n\n3\n00:09:00,000 --> 00:09:01,000\nzu spät\n```")
    ed.apply_ai_answer()
    assert [w.text for w in ed.words] == ["Rush", "B", "los!"]
