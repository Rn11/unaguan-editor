"""GUI unter widrigen Bedingungen: kaputte Dateien, unsinnige Eingaben, keine Schreibrechte, volle Platte,
kaputte Videos, kein Netz. Erwartet: verständliche deutsche Meldung, kein Absturz, Projekt bleibt heil.

pytest-qt meldet jede Ausnahme in Qt-Slots/-Callbacks als Testfehler; deshalb reicht „läuft durch“.
"""
from __future__ import annotations

import errno
import json
import random
from pathlib import Path

import pytest

pytest.importorskip("PySide6")
pytest.importorskip("pytestqt")

from PySide6.QtWidgets import QMessageBox  # noqa: E402

from discowars import model as M  # noqa: E402
from discowars import package, updates  # noqa: E402
from discowars.gui import util as U  # noqa: E402
from discowars.gui.main_window import MainWindow  # noqa: E402

DATA = Path(__file__).parent / "data"
CSV = DATA / "wertungen.csv"


@pytest.fixture
def boxes(monkeypatch):
    """Alle Meldungsfenster abfangen (sonst blockieren sie den Test)."""
    seen: list[tuple[str, str, str]] = []

    def rec(kind):
        def f(_parent, title, text, *a, **k):
            seen.append((kind, title, text))
            return QMessageBox.StandardButton.Ok
        return f
    for kind in ("critical", "warning", "information"):
        monkeypatch.setattr(QMessageBox, kind, rec(kind))
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    return seen


@pytest.fixture
def win(qtbot, monkeypatch, boxes):
    w = MainWindow()
    monkeypatch.setattr(w, "_ask_save", lambda: QMessageBox.StandardButton.Discard)
    monkeypatch.setattr(w, "info_box", lambda *a, **k: None)
    qtbot.addWidget(w)
    w.resize(1400, 850)
    w.show()
    qtbot.waitExposed(w)
    yield w
    for r in list(w._runners):
        r.thread.cancel()
        r.thread.wait(10000)
    w.dirty = False


def _no_python_jargon(text: str) -> None:
    for word in ("Traceback", "object has no attribute", "NoneType", "could not convert", "invalid literal",
                 "Errno", "OverflowError", "TypeError", "KeyError"):
        assert word not in text, text


BAD_FILES = {
    "leer.punkte.json": b"",
    "binaer.punkte.json": bytes(range(256)) * 4,
    "abgeschnitten.punkte.json": b'{"format": "discowars-punkte", "events": [{"t": 1, "ki',
    "liste.punkte.json": b"[1, 2, 3]",
    "zahl.punkte.json": b"42",
    "tief.punkte.json": b"[" * 100_000 + b"]" * 100_000,
    "riesenanzahl.punkte.json": json.dumps({"product_count": 10**9}).encode(),
    "nullbreite.punkte.json": json.dumps({"width": 0, "height": -1}).encode(),
    "unendlich.punkte.json": b'{"events": [{"t": Infinity, "kind": "ende"}]}',
    "riesenzahl.punkte.json": ('{"events": [{"t": 1' + "0" * 500 + ', "kind": "ende"}]}').encode(),
    "personen.punkte.json": b'{"persons": [1, 2]}',
    "ereignis.punkte.json": b'{"events": ["quatsch"]}',
    "fremd.punkte.json": b'{"format": "etwas-anderes"}',
    "ansi.csv": "zeit;typ;produkt\n1;test;1\n2;aufloesung;1;;;Müller\n".encode("cp1252"),
    "kaputt.csv": b"zeit;typ\n1;quatsch\n",
    "ohnekopf.csv": b"1;2;3\n",
}


def test_open_broken_files_shows_german_message(win, boxes, tmp_path):
    win.open_path(str(CSV))
    before = len(win.project.events)
    for name, raw in BAD_FILES.items():
        f = tmp_path / name
        f.write_bytes(raw)
        boxes.clear()
        ok = win.open_path(str(f))
        if ok:            # z. B. ANSI-CSV ist gültig
            assert name.endswith(".csv"), name
            win.open_path(str(CSV))
            continue
        assert boxes and boxes[-1][0] == "critical", name
        _no_python_jargon(boxes[-1][2])
        assert len(win.project.events) == before, name


def test_open_missing_and_directory(win, boxes, tmp_path):
    assert not win.open_path(str(tmp_path / "gibtsnicht.punkte.json"))
    assert "nicht gefunden" in boxes[-1][2]
    assert not win.open_path(str(tmp_path))
    _no_python_jargon(boxes[-1][2])


def test_save_without_permission_or_space(win, boxes, monkeypatch, tmp_path):
    win.open_path(str(CSV))
    for exc, expect in ((PermissionError(errno.EACCES, "Permission denied", "x"), "Keine Berechtigung"),
                        (OSError(errno.ENOSPC, "No space left on device", "x"), "voll")):
        def boom(*a, _e=exc, **k):
            raise _e
        monkeypatch.setattr(M, "save_project", boom)
        assert not win.save_to(str(tmp_path / "p.punkte.json"))
        assert expect in boxes[-1][2]
        assert win.dirty                       # nicht als gespeichert markieren


def test_save_atomic_on_disk_full(tmp_path, monkeypatch):
    """Platte voll mitten im Schreiben: alte Datei bleibt heil, keine .tmp-Reste."""
    f = tmp_path / "p.punkte.json"
    M.save_project(M.Project(title="ALT"), f)
    real_dump = json.dump

    def dump(obj, fp, **k):
        fp.write("{")
        raise OSError(errno.ENOSPC, "No space left on device")
    monkeypatch.setattr(json, "dump", dump)
    with pytest.raises(OSError):
        M.save_project(M.Project(title="NEU"), f)
    monkeypatch.setattr(json, "dump", real_dump)
    assert M.load_project(f).title == "ALT"
    assert [x.name for x in tmp_path.iterdir()] == ["p.punkte.json"]


def test_package_export_disk_full_reports_error(win, boxes, qtbot, monkeypatch, tmp_path):
    win.open_path(str(CSV))

    def full(img, path):
        raise OSError(errno.ENOSPC, "No space left on device", path)
    monkeypatch.setattr(package, "_save_png", full)
    errors = []
    monkeypatch.setattr(win, "run_task", _run_task_capturing(win, errors))
    r = win.start_package_export(str(tmp_path / "paket"), start=0, end=40, notify=False, show_dialog=False)
    qtbot.waitUntil(lambda: bool(errors), timeout=60000)
    r.thread.wait(10000)
    assert "Datenträger ist voll" in errors[0]


def test_package_export_target_is_a_file(win, qtbot, monkeypatch, tmp_path):
    win.open_path(str(CSV))
    f = tmp_path / "datei"
    f.write_text("x")
    errors = []
    monkeypatch.setattr(win, "run_task", _run_task_capturing(win, errors))
    win.start_package_export(str(f), start=0, end=5, notify=False, show_dialog=False)
    qtbot.waitUntil(lambda: bool(errors), timeout=30000)
    _no_python_jargon(errors[0])


def _run_task_capturing(win, errors):
    orig = MainWindow.run_task

    def run_task(title, fn, on_success=None, on_error=None, show_dialog=True):
        return orig(win, title, fn, on_success, errors.append, show_dialog=show_dialog)
    return run_task


def test_preview_video_with_broken_video(tmp_path):
    pytest.importorskip("discowars.tools")
    from discowars.tools import find_tool
    if not (find_tool("ffmpeg") and find_tool("ffprobe")):
        pytest.skip("ffmpeg fehlt")
    p = M.load_any(CSV)
    bad = tmp_path / "kaputt.mp4"
    bad.write_bytes(bytes(random.Random(1).getrandbits(8) for _ in range(20000)))
    out = tmp_path / "out.mp4"
    with pytest.raises(ValueError, match="lässt sich nicht lesen"):
        package.export_preview_video(p, out, video=str(bad), start=0, end=1)
    assert not out.exists()
    with pytest.raises(FileNotFoundError):
        package.export_preview_video(p, out, video=str(tmp_path / "weg.mp4"), start=0, end=1)


def test_explain_ffmpeg_error():
    assert "voll" in package.explain_ffmpeg_error("av_interleaved_write_frame(): No space left on device")
    assert "Berechtigung" in package.explain_ffmpeg_error("x.mp4: Permission denied")
    assert "beschädigt" in package.explain_ffmpeg_error("moov atom not found")
    assert "ffmpeg" in package.explain_ffmpeg_error("irgendwas")


def test_set_broken_video_does_not_crash(win, qtbot, tmp_path):
    bad = tmp_path / "kaputt.mp4"
    bad.write_bytes(b"\x00" * 5000)
    win.set_video(str(bad))
    qtbot.wait(500)
    win.set_video(str(tmp_path / "gibtsnicht.mp4"))
    qtbot.wait(200)
    win.set_video("")
    win.model.rowCount()


NASTY_LINES = ["1:02 test 1", "1:05 punkte 1 A 7", "1e999 ende", "99999999999:00 ende", "1:00 test 99999999999999",
               "1:00 punkte 1 A nan", "1:00 punkte 1 A 1e999", "1:00 punkte 1 Niemand 5", "Titel: " + "W" * 3000,
               "Produkte: 1e300", "Produkte: 0", "Personen: ", "Personen: A=Sven, A=Lars", "Stil: gibtsnicht",
               "Bezeichnung: {n.foo}", "Bezeichnung: {n:>99999999}", "\x00", "<<<", "{", "```", "", "#", "  ",
               "0:00 auflösung 1", "0:00 auflösung 1 " + "M" * 500, "-1:00 test 1", "0:01:02:03 test 1",
               "1:00 endstand", "1:00 ende", "Endstanddauer: -5", "=== TRANSKRIPT (SRT) ==="]


def test_text_editor_survives_nasty_lines(win, qtbot):
    rnd = random.Random(7)
    panel = win.text_panel
    for _ in range(60):
        text = "\n".join(rnd.choice(NASTY_LINES) for _ in range(rnd.randint(1, 8)))
        panel.edit.setPlainText(text)
        panel.apply_now(quiet=True)
    panel.edit.setPlainText("\n".join(NASTY_LINES))
    panel.apply_now(quiet=True)
    assert panel.errors.count() > 0
    M.check(win.project)


NASTY_AI = [
    "", "   ", "Leider kann ich das Video nicht sehen.", "{", "[]", "{}", "[" * 50_000 + "]" * 50_000,
    '{"events": [{"t": Infinity, "kind": "ende"}]}', '{"events": [{"t": 1e999, "kind": "ende"}]}',
    '{"events": [{"t": 1, "kind": "test", "product": 1' + "0" * 400 + '}]}',
    '{"produkte": Infinity, "events": []}', '{"produkte": 1' + "0" * 400 + ', "events": []}',
    '{"events": [{"t": 1, "kind": "punkte", "product": 1, "person": "A", "points": NaN}]}',
    '{"events": "keine"}', '{"events": [1, 2]}', '{"personen": 5, "events": []}',
    "<vorgabe><ereignis t='inf' typ='ende'/></vorgabe>", "<vorgabe><ereignis",
    "<!DOCTYPE x [<!ENTITY a 'b'>]><vorgabe>&a;</vorgabe>",
    "1:00 test 1\n1:05 punkte 1 A 7\n=== TRANSKRIPT (SRT) ===\n1\n00:00:01,000 --> 00:00:02,000\n[Sven] Hallo\n",
    "=== TRANSKRIPT (SRT) ===\n1\n99:99:99,999 --> 00:00:00,000\n\x00\n",
    "```json\n{\"events\": [{\"t\": \"1:00\", \"kind\": \"test\", \"product\": 1}]}\n```",
]


def test_ai_reply_never_crashes(win, monkeypatch):
    shown = []
    monkeypatch.setattr(win, "show_suggestions", lambda *a, **k: shown.append(a))
    for text in NASTY_AI:
        err = win.apply_ai_text(text)
        assert isinstance(err, str)
        _no_python_jargon(err)


def test_import_broken_transcripts(win, boxes, tmp_path):
    cases = {"t.json": b'{"segments": 5}', "t2.json": b"[1,2", "t.srt": b"\x00\x01\x02",
             "t.txt": "1:00 Hallo".encode("utf-16"), "t3.json": b"[" * 100_000}
    for name, raw in cases.items():
        f = tmp_path / name
        f.write_bytes(raw)
        boxes.clear()
        win.import_transcript(str(f))
        if boxes:
            _no_python_jargon(boxes[-1][2])


def test_update_check_offline(monkeypatch):
    def offline(*a, **k):
        raise OSError("Netzwerk nicht erreichbar")
    monkeypatch.setattr(updates, "fetch_releases", offline)
    assert updates.check() is None
    with pytest.raises(OSError):
        updates.check(raise_errors=True)


def test_update_check_garbage_answer(monkeypatch):
    for answer in ([], [1, 2], [{"tag_name": None}], [{"tag_name": "discowars-vkaputt", "assets": 5}],
                   [{"tag_name": "discowars-v99.0.0", "assets": [{"name": None, "size": "x"}]}], {"x": 1}):
        monkeypatch.setattr(updates, "fetch_releases", lambda *a, _r=answer, **k: _r)
        updates.check()            # darf nicht werfen


def test_friendly_error_texts():
    assert "Berechtigung" in U.friendly_error(PermissionError(13, "x", "C:/a"))
    assert "voll" in U.friendly_error(OSError(28, "x"))
    assert "schon eine Datei" in U.friendly_error(FileExistsError(17, "x", "a"))
    assert "Arbeitsspeicher" in U.friendly_error(MemoryError())
