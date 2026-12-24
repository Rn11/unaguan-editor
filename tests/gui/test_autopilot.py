"""Tab Autopilot: Vorschläge ansehen, ändern und erst dann eintragen."""
import threading

import pytest
from PySide6.QtCore import Qt, QThread

from cs2clipper.core import autopilot as ap
from cs2clipper.core import autopilot_signals as sig
from cs2clipper.core import whisper
from cs2clipper.core.subtitles import Word
from cs2clipper.gui import tiktok_editor
from cs2clipper.gui.main_window import MainWindow


def fake(*_a, **_k):
    return sig.Analysis(12.0, [sig.Event(3.0, sig.KILL), sig.Event(4.0, sig.KILL), sig.Event(4.5, sig.LAUT, 9.0, 5.0)],
                        [-50.0] * 120)


@pytest.fixture
def win(qtbot, monkeypatch, video_dir):
    monkeypatch.setattr(sig, "analyse", fake)
    w = MainWindow()
    qtbot.addWidget(w)
    w.show()
    yield w
    w.close()


def ready(win, qtbot, video, notes=None):
    win.add_videos([video])
    qtbot.waitUntil(lambda: bool(win.assignments and win.assignments[0].info.duration), timeout=15000)
    if notes is not None:
        win.add_notes([notes])
        win.parse_and_assign()
    win.tabs.setCurrentWidget(win.autopilot)
    v = win.autopilot
    if v.draft is None:
        v.analyse()
    qtbot.waitUntil(lambda: v.busy is None and v.draft is not None, timeout=15000)
    return v


def test_without_notes_nothing_is_written_before_apply(win, qtbot, video_dir):
    v = ready(win, qtbot, video_dir / "aufnahme_unbekannt.mkv")
    s, = v.draft.scenes
    assert s.comment == "Doppelkill" and v.current is s and v.table.rowCount() == 1
    assert win.docs == [] and win.free_text.toPlainText() == "" and not win.zoom_book.videos
    v.start_box.setValue(1)
    v.end_box.setValue(9)
    v.comment.setText("Mein Clip")
    v.comment.textEdited.emit("Mein Clip")
    v._add_zoom()
    assert (s.start, s.end, s.edited) == (1, 9, True) and len(s.zooms) == 2
    v.strict.setValue(90)               # neu berechnen lässt Geändertes in Ruhe
    assert v.draft.scenes == [s]
    v.apply()
    assert win.free_text.toPlainText().splitlines()[-1] == "0:01\t0:09\tMein Clip"
    job, = win.selected_jobs()
    assert job.clip.comment == "Mein Clip" and [z.label for z in job.zooms] == ["Killfeed", "Chat"]
    win.tabs.setCurrentWidget(v)
    assert [(x.origin, x.use) for x in v.draft.scenes] == [(ap.NOTIZ, False)]


def test_adds_to_notes_file_and_undo(win, qtbot, video_dir, tmp_path):
    notes = tmp_path / "n.txt"
    notes.write_text("cs2_002:\n0:08\t0:10\talt\n", encoding="utf-8")
    v = ready(win, qtbot, video_dir / "cs2_002.mkv", notes)
    assert [s.origin for s in v.draft.scenes] == [ap.NEU, ap.NOTIZ]
    v.apply()
    lines = notes.read_text(encoding="utf-8").splitlines()
    assert lines[0] == "cs2_002:" and "Doppelkill" in lines[1] and lines[2] == "0:08\t0:10\talt"
    assert len(win.selected_jobs()) == 1
    win.undo_edit()
    assert notes.read_text(encoding="utf-8") == "cs2_002:\n0:08\t0:10\talt\n"


def test_unchecked_and_draft_survive(win, qtbot, video_dir):
    v = ready(win, qtbot, video_dir / "cs2_003.mkv")
    v.table.item(0, 0).setCheckState(Qt.Unchecked)
    assert not v.apply_btn.isEnabled()
    v._options_changed()
    assert not v.draft.scenes[0].use
    assert not ap.load_draft(v.draft_name).scenes[0].use


def test_speech(win, qtbot, video_dir, monkeypatch):
    v = ready(win, qtbot, video_dir / "cs2_001.mkv")
    threads = []

    def transcribe(_src, *, start, duration, **_k):
        threads.append(QThread.currentThread())
        return [Word(4.0 - start, 4.4 - start, "Alter"), Word(4.4 - start, 4.9 - start, "krass")]
    monkeypatch.setattr(whisper, "transcribe", transcribe)
    monkeypatch.setattr(tiktok_editor, "confirm_download", lambda *a: True)
    seen = []
    orig = v._refresh
    monkeypatch.setattr(v, "_refresh", lambda: (seen.append(QThread.currentThread()), orig()))
    v.recognise()
    qtbot.waitUntil(lambda: v.busy is None and bool(v.draft.scenes[0].words), timeout=15000)
    assert threads[0] is not win.thread() and all(t is win.thread() for t in seen)     # Anzeige nur im GUI-Thread
    assert v.subs_table.rowCount() >= 1 and "alter" in v.draft.scenes[0].comment
    v.subs_table.item(0, 1).setText("Alda krass")
    v.apply()
    job, = win.selected_jobs()
    words, covered = tiktok_editor.load_job_words(job)
    assert [w.text for w in words] == ["Alda", "krass"] and abs(words[0].start - (4.0 - job.start)) < 0.01
    assert covered == (0.0, job.duration)


def test_preview_and_cancel(win, qtbot, video_dir, monkeypatch):
    v = ready(win, qtbot, video_dir / "cs2_002.mkv")
    qtbot.waitUntil(lambda: v._render is None and not v.still.pixmap().isNull(), timeout=20000)
    v.play()
    qtbot.waitUntil(lambda: v.stack.currentIndex() == 1, timeout=20000)
    v.stop()
    started = threading.Event()

    def slow(*a):
        started.set()
        a[-1].wait(10)
        raise sig.Cancelled("abgebrochen")
    monkeypatch.setattr(sig, "analyse", slow)
    scenes = list(v.draft.scenes)
    v.analyse()
    qtbot.waitUntil(started.is_set, timeout=5000)
    v.cancel()
    assert v.busy is None and v.draft.scenes == scenes


def test_time_box(win):
    b = win.autopilot.start_box
    assert b.textFromValue(211) == "3:31" and b.valueFromText("1:02:03") == 3723 and b.valueFromText("45") == 45
