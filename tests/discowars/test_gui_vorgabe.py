"""GUI: Text-Editor, Zeitleiste verschieben, KI-Auftrag und KI-Vorgabe mit Projektangaben."""
from pathlib import Path

import pytest

pytest.importorskip("PySide6")
pytest.importorskip("pytestqt")

from PySide6.QtCore import QPoint, Qt  # noqa: E402
from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402

from discowars.gui.main_window import MainWindow  # noqa: E402
from discowars.model import Event, import_csv  # noqa: E402

CSV = Path(__file__).parent / "data" / "wertungen.csv"


@pytest.fixture
def win(qtbot, monkeypatch):
    w = MainWindow()
    monkeypatch.setattr(w, "_ask_save", lambda: QMessageBox.StandardButton.Discard)
    monkeypatch.setattr(w, "info_box", lambda *a, **k: None)
    qtbot.addWidget(w)
    w.resize(1600, 900)
    w.show()
    qtbot.waitExposed(w)
    yield w
    w.dirty = False


def _set_text(panel, text):
    panel.edit.setPlainText(text)


def test_text_editor_shows_project_and_follows_changes(win):
    win.tabs.setCurrentWidget(win.text_panel)       # verdeckt wird der Text erst beim Öffnen erneuert
    win.project.events[:] = import_csv(CSV)
    win.project_changed()
    text = win.text_panel.edit.toPlainText()
    assert "personen: A=Sven, B=Lars" in text and "punkte    2 Lars 6" in text
    win.add_event(Event(500.0, "tabelle"))
    assert "8:20,00 endstand" in win.text_panel.edit.toPlainText()


def test_text_editor_live_apply_with_undo(qtbot, win):
    win.tabs.setCurrentWidget(win.text_panel)       # verdeckt wird der Text erst beim Öffnen erneuert
    panel = win.text_panel
    _set_text(panel, "titel: PROBE\nprodukte: 2\n\n0:05 test 1\n0:20 punkte 1 Sven 7\n0:25 punkte 1 Lars 6,5\n")
    qtbot.waitUntil(lambda: len(win.project.events) == 3, timeout=3000)
    assert win.project.title == "PROBE" and win.project.product_count == 2
    assert win.settings is not None
    assert [(e.person, e.points) for e in win.project.events[1:]] == [("A", 7), ("B", 6.5)]
    # Tippen wird zusammengefasst und überschreibt den getippten Text nicht
    assert panel.edit.toPlainText().startswith("titel: PROBE")
    win.undo()
    assert win.project.events == [] and win.project.title != "PROBE"
    assert "PROBE" not in panel.edit.toPlainText()


def test_text_editor_errors_keep_project(qtbot, win):
    win.project.events[:] = [Event(1.0, "test", product=1)]
    win.project_changed()
    panel = win.text_panel
    _set_text(panel, "0:01 test 1\n0:05 punkte 1 Sven\n")
    qtbot.wait(900)
    assert win.project.events == [Event(1.0, "test", product=1)]
    assert panel.errors.count() == 1 and "Zeile 2" in panel.errors.item(0).text()
    assert "Fehler" in panel.status.text()
    # Fremde Änderung ersetzt den kaputten Text nicht
    win.add_event(Event(9.0, "ende"))
    assert "punkte 1 Sven\n" in panel.edit.toPlainText()
    panel.reload(force=True)
    assert panel.errors.count() == 0 and "ende" in panel.edit.toPlainText()


def test_text_editor_manual_mode_and_insert_time(qtbot, win):
    panel = win.text_panel
    panel.live_cb.setChecked(False)
    _set_text(panel, "")
    win.seek(12.34)
    panel.insert_time()
    panel.edit.insertPlainText("test 1")
    assert panel.edit.toPlainText().startswith("0:12,34  test 1")
    qtbot.wait(900)
    assert win.project.events == []          # ohne Live nichts übernommen
    assert panel.apply_now()
    assert win.project.events == [Event(12.34, "test", product=1)]
    # Strg+T auf einer Zeile mit Zeit ersetzt die Zeit
    win.seek(20.0)
    panel.insert_time()
    assert panel.edit.toPlainText().startswith("0:20,00  test 1")


def test_text_editor_double_click_seeks(win):
    win.tabs.setCurrentWidget(win.text_panel)       # verdeckt wird der Text erst beim Öffnen erneuert
    win.project.events[:] = [Event(65.0, "test", product=1)]
    win.project_changed()
    panel = win.text_panel
    line = next(i + 1 for i, ln in enumerate(panel.edit.toPlainText().splitlines()) if "test" in ln
                and ln.strip()[0].isdigit())
    panel._line_activated(line)
    assert win.position() == pytest.approx(64.0)


def test_timeline_drag_moves_event(qtbot, win):
    ev = Event(30.0, "test", product=1)
    win.project.events[:] = [ev]
    win.project_changed()
    tl = win.timeline
    tl.set_duration(100.0)
    x0 = int(round(tl._x(30.0)))
    x1 = int(round(tl._x(50.0)))
    qtbot.mousePress(tl, Qt.MouseButton.LeftButton, pos=QPoint(x0, 40))
    qtbot.mouseMove(tl, QPoint(x0 + 10, 40))
    qtbot.mouseMove(tl, QPoint(x1, 40))
    qtbot.mouseRelease(tl, Qt.MouseButton.LeftButton, pos=QPoint(x1, 40))
    assert win.project.events[0].t == pytest.approx(50.0, abs=0.5)
    win.undo()
    assert win.project.events[0].t == 30.0
    x0 = int(round(tl._x(30.0)))             # Dauer kann sich durch das Rückgängig geändert haben
    # Klick ohne Ziehen springt nur zur Marke
    qtbot.mouseClick(tl, Qt.MouseButton.LeftButton, pos=QPoint(x0 + 2, 40))
    assert win.project.events[0].t == 30.0 and win.position() == pytest.approx(30.0)
    # Umschalt = nur springen
    qtbot.mouseClick(tl, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.ShiftModifier, QPoint(x0 + 4, 40))
    assert win.position() != pytest.approx(30.0, abs=0.01)


def test_ai_panel_builds_copies_and_remembers(qtbot, win):
    win.project.events[:] = [Event(5.0, "test", product=1)]
    win.project_changed()
    win.ai_prompt_dialog()
    panel = win.ai_panel
    assert win.tabs.currentWidget() is panel
    panel.source.setCurrentIndex(panel.source.findData("video"))
    panel.fmt.setCurrentIndex(panel.fmt.findData("text"))
    panel.include.setChecked(True)
    panel.context.setPlainText("Folge Eiskaffee")
    panel._changed_now()
    clip = win.copy_ai_prompt()
    assert QApplication.clipboard().text() == clip
    assert "angehängte Video" in clip and "Folge Eiskaffee" in clip and "BISHERIGE EREIGNISLISTE" in clip
    assert win.project.ai["source"] == "video" and win.project.ai["format"] == "text"
    assert win.project.ai["context"] == "Folge Eiskaffee" and win.dirty
    # Baustein abschalten und Text ändern -> Prompt folgt
    rows = [b.id for b in panel.template.blocks]
    panel.blocks.item(rows.index("negativ")).setCheckState(Qt.CheckState.Unchecked)
    panel.blocks.setCurrentRow(rows.index("rolle"))
    panel.block_edit.setPlainText("# ROLLE\nDu bist ein sehr genauer Zähler.")
    panel._changed_now()
    text = panel.prompt()
    assert "SO NICHT" not in text and "sehr genauer Zähler" in text
    assert "✎" in panel.blocks.item(rows.index("rolle")).text()
    # als Vorlage speichern, Universalprompt wählen, Vorlage wieder laden
    path = panel.save_template_as("Meine Folge")
    assert path and path.exists()
    panel._template_chosen(0)
    assert "SO NICHT" in panel.prompt()
    idx = panel.tpl_combo.findText("Meine Folge")
    panel._template_chosen(idx)
    assert "sehr genauer Zähler" in panel.prompt() and "SO NICHT" not in panel.prompt()
    # eigener Baustein
    panel.add_block("Marken", "# MARKEN\nMögliche Marken: Aldi, Lidl, Netto.")
    panel._changed_now()
    assert "Mögliche Marken: Aldi" in panel.prompt()


def test_ai_panel_reply_errors_inline(qtbot, win, monkeypatch):
    panel = win.ai_panel
    panel.reply.setPlainText("Das kann ich leider nicht.")
    panel.submit_reply()
    assert "weder gültiges JSON" in panel.reply_error.text()
    shown = {}
    monkeypatch.setattr(win, "show_suggestions", lambda s, *a, **k: shown.update(s=s))
    panel.reply.setPlainText("0:05 test 1")
    panel.submit_reply()
    assert panel.reply_error.text() == "" and len(shown["s"]) == 1 and panel.reply.toPlainText() == ""


def test_paste_ai_reply_applies_meta_and_events(qtbot, win, monkeypatch):
    from discowars.gui import main_window as MW
    monkeypatch.setattr(MW.AiReplyDialog, "exec", lambda self: MW.AiReplyDialog.DialogCode.Accepted)
    seen = {}

    def fake_exec(dlg):
        seen["rows"] = dlg.table.rowCount()
        seen["meta"] = sorted(dlg.meta_checks)
        seen["unchecked"] = [r for r in range(dlg.table.rowCount())
                             if dlg.table.item(r, 0).checkState() != Qt.CheckState.Checked]
        return MW.SuggestionDialog.DialogCode.Accepted
    monkeypatch.setattr(MW.SuggestionDialog, "exec", fake_exec)
    reply = ("<discowars><projekt titel='FINALE' produkte='3'/>"
             "<ereignis t='0:05' typ='test' nr='1' sicherheit='0.95'/>"
             "<ereignis t='0:09' typ='punkte' nr='1' person='Sven' punkte='4' sicherheit='0.3'/></discowars>")
    win.paste_ai_reply(reply)
    assert seen == {"rows": 2, "meta": ["product_count", "title"], "unchecked": [1]}
    assert win.project.title == "FINALE" and win.project.product_count == 3
    assert [e.kind for e in win.project.events] == ["test"]
    win.tabs.setCurrentWidget(win.text_panel)       # verdeckt wird der Text erst beim Öffnen erneuert
    assert "titel: FINALE" in win.text_panel.edit.toPlainText()
    win.undo()
    assert win.project.title != "FINALE" and win.project.events == []


def test_update_banner_and_menu(win):
    from discowars import updates as U
    info = U.newest([{"tag_name": "discowars-v99.0.0", "html_url": "https://github.com/x", "assets": []}], "0.1.0")
    win._update_result(info, False, "")
    assert win.update_label.isVisible() or "99.0.0" in win.update_label.text()
    assert "Setup herunterladen" in win.update_label.text()      # Quellcode-Start: kein Selbst-Update
    texts = [a.text() for m in win.menuBar().findChildren(type(win.recent_menu)) for a in m.actions()]
    assert "Jetzt nach Updates suchen" in texts and "Beim Start nach Updates suchen" in texts


def test_transcript_import_feeds_prompt_without_popup(win, monkeypatch):
    called = []
    monkeypatch.setattr(win, "show_suggestions", lambda *a, **k: called.append(1))
    win.open_any(str(Path(__file__).parent / "data" / "blindtest_auszug.json"))
    assert win.segments and called == []          # Regel-Vorschläge nur noch über das Menü
    win.ai_panel.source.setCurrentIndex(win.ai_panel.source.findData("transkript"))
    assert "# TRANSKRIPT" in win.ai_panel.prompt()


SRT_REPLY = """{"ereignisse": [{"t": "0:05", "typ": "test", "nr": 1}]}
=== TRANSKRIPT (SRT) ===
1
00:00:04,000 --> 00:00:06,500
[Sprecher] Produkt Nummer eins.

2
00:00:08,000 --> 00:00:09,000
[Lars] Ich gebe eine Sieben.
"""


def test_ai_reply_with_srt_transcript_saved_and_exported(qtbot, win, monkeypatch, tmp_path):
    from discowars.gui import main_window as MW
    from discowars import model as M
    seen = {}

    def fake_exec(dlg):
        seen["visible"] = not dlg.transcript_cb.isHidden()
        return MW.SuggestionDialog.DialogCode.Accepted
    monkeypatch.setattr(MW.SuggestionDialog, "exec", fake_exec)
    assert win.apply_ai_text(SRT_REPLY) == ""
    assert seen["visible"] and [e.kind for e in win.project.events] == ["test"]
    assert [s.speaker for s in win.segments] == ["Sprecher", "B"]
    assert win.project.transcript[1]["text"] == "Ich gebe eine Sieben."
    # im Projekt gespeichert und beim Öffnen wieder da
    path = tmp_path / "folge.punkte.json"
    assert win.save_to(str(path))
    assert M.load_any(str(path)).transcript[0]["speaker"] == "Sprecher"
    win.segments = []
    assert win.open_path(str(path)) and len(win.segments) == 2
    out = tmp_path / "folge.srt"
    assert win.export_srt(str(out))
    assert "[Lars] Ich gebe eine Sieben." in out.read_text(encoding="utf-8")


def test_ai_reply_transcript_only(win):
    srt = SRT_REPLY.split("=== TRANSKRIPT (SRT) ===")[1]
    assert win.apply_ai_text(srt) == ""
    assert len(win.segments) == 2 and win.project.events == [] and win.dirty


def test_ai_panel_asks_for_srt(win):
    panel = win.ai_panel
    panel.source.setCurrentIndex(panel.source.findData("video"))
    panel.want_srt.setChecked(True)
    assert "=== TRANSKRIPT (SRT) ===" in panel.prompt() and panel.options()["transcript"] is True
    panel.want_srt.setChecked(False)
    assert "TRANSKRIPT MITLIEFERN" not in panel.prompt()


def test_ai_is_recommended_way(win):
    assert win.tabs.tabText(0) == "KI (empfohlen)"
    win.new_project()
    assert win.tabs.currentWidget() is win.ai_panel
    assert not win.ai_hint.isHidden()
    win.add_event(Event(5.0, "test", 1))
    assert win.ai_hint.isHidden()
