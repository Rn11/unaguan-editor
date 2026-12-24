"""Autopilot-Tab: vorschlagen, ansehen, ändern, rendern."""
import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QInputDialog

from cs2clipper.core import autopilot as ap
from cs2clipper.core import autopilot_render, state
from cs2clipper.gui import folders
from cs2clipper.gui.autopilot import S_CHECK, S_ON, ClockSpin, RulesDialog
from tests.gui.test_feedback_090 import load, win  # noqa: F401

NOTES = "cs2_001:\n0:01\t0:03\terster\n[0:05\t0:07]\tnaja\ncs2_002:\n0:02\t0:06\tchat lustig\n0:07\t0:09~\tkobe\n"


@pytest.fixture
def tab(win, qtbot, video_dir, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setenv("CS2CLIPPER_ENCODER", "libx264")
    p = tmp_path / "auto.txt"
    p.write_text(NOTES, encoding="utf-8")
    load(win, qtbot, video_dir, p, tmp_path)
    win.tabs.setCurrentWidget(win.autopilot)
    a = win.autopilot
    assert a.build()
    qtbot.waitUntil(lambda: a.job is None, timeout=60000)
    qtbot.waitUntil(a._preview_ready, timeout=60000)
    return a


def titles(a):
    return [s.title for s in a.plan.active]


def test_proposal_review_change_and_render(tab, win, qtbot, tmp_path):  # noqa: F811
    a = tab
    assert titles(a) == ["Logo", "erster", "chat lustig", "kobe", "Endkarte"]
    assert "3 Szenen" in a.info.text()
    qtbot.waitUntil(lambda: a.screen.image is not None)
    assert not (tmp_path / "out" / "autopilot").exists()       # ohne Klick wird nichts geschrieben
    chat = a.plan.active[2]
    a.select_scene(chat)
    qtbot.waitUntil(a._preview_ready, timeout=60000)
    assert a.decisions.rowCount() == 1 and "Zoom Chat" in a.decisions.item(0, 1).text() and a.decisions.item(0, 2).text()
    assert a.table.item(3, S_CHECK).text()                     # „~“ ist zum Prüfen markiert

    a.decisions.item(0, 0).setCheckState(Qt.Unchecked)
    qtbot.waitUntil(lambda: not chat.decisions[0].on and a._preview_ready(), timeout=60000)
    assert not ap.resolve(chat).zooms and chat.decisions[0].changed
    a.end_spin.setValue(5.0)
    assert ap.bounds(chat)[1] == 5 and "von dir" in a.decisions.item(1, 3).text()
    a.start_spin.setValue(9)                                    # Start hinter dem Ende geht nicht
    assert ap.bounds(chat)[0] == 2 and a.start_spin.value() == 2

    a.table.item(1, S_ON).setCheckState(Qt.Unchecked)
    qtbot.waitUntil(lambda: "erster" not in titles(a))
    a.select_scene(a.plan.active[2])
    a.move_scene(-1)
    assert titles(a) == ["Logo", "kobe", "chat lustig", "Endkarte"]

    a._save()
    assert [s.title for s in ap.Plan.load().active] == titles(a)
    folders.last_prompt = None
    a.render_btn.click()
    assert not a.table.isEnabled() and a.cancel_btn.isEnabled()
    qtbot.waitUntil(lambda: a.job is None, timeout=90000)
    out = tmp_path / "out" / "autopilot" / "Folge_Autopilot.mp4"
    assert out.exists() and folders.last_prompt == ("Folge fertig", out.parent), a.status.text()
    assert "[ ] Zoom Chat" in out.with_name("Folge_Autopilot_schnittplan.txt").read_text(encoding="utf-8-sig")


def test_add_excluded_scene_text_zoom_and_card(tab, qtbot, monkeypatch):
    a = tab
    a.show_all.setChecked(True)
    row = next(i for i, s in enumerate(a._shown()) if s.title == "naja")
    a.table.item(row, S_ON).setCheckState(Qt.Checked)
    qtbot.waitUntil(lambda: "naja" in titles(a) and a.job is None, timeout=30000)
    assert a.scene.title == "naja" and a.scene.analysed
    qtbot.waitUntil(a._preview_ready, timeout=60000)
    monkeypatch.setattr(QInputDialog, "getText", lambda *_, **__: ("Hallo", True))
    a.seek_source(6)
    a.add_text()
    assert a.decision.text == "Hallo" and a.text_edit.isEnabled()
    a.text_edit.setText("Moin")
    a._text_edited()
    a.dur_spin.setValue(0.5)
    assert (a.scene.decisions[-1].text, a.scene.decisions[-1].dur) == ("Moin", 0.5)
    a.add_zoom_area(a.win.zoom_book.area("minimap"))
    assert a.scene.decisions[-1].kind == ap.ZOOM
    a.select_scene(a.plan.active[-1])
    a.text_edit.setText("Ende gut")
    a._text_edited()
    assert a.plan.active[-1].text == "Ende gut" and state.get_setting("autopilot_optionen")["end_text"] == "Ende gut"
    # neuer Vorschlag behält alles
    a.build()
    qtbot.waitUntil(lambda: a.job is None, timeout=60000)
    assert "naja" in titles(a) and a.plan.active[-1].text == "Ende gut"
    assert [d.text for d in next(s for s in a.plan.active if s.title == "naja").decisions if d.kind == ap.TEXT] == ["Moin"]


def test_whole_episode_preview_and_cancel(tab, qtbot, monkeypatch):
    a = tab
    a.preview_episode()
    qtbot.waitUntil(lambda: a.job is None, timeout=90000)
    assert a._whole and a._playing is not None and a._playing.name == "Vorschau.mp4", a.status.text()
    a.select_scene(a.plan.active[1])
    qtbot.waitUntil(lambda: not a._whole and a._preview_ready() and a._playing.name != "Vorschau.mp4", timeout=60000)

    def wait(plan, folder, cancel, progress):
        cancel.wait(20)
        return autopilot_render.RenderResult(False, error="abgebrochen")
    a._render(wait, "x")
    a.cancel_btn.click()
    qtbot.waitUntil(lambda: a.job is None, timeout=10000)
    assert a.status.text().startswith("Abgebrochen") and a.render_btn.isEnabled()


def test_notes_change_is_noticed(tab, win):  # noqa: F811
    assert "geändert" not in tab.info.text()
    win.edit_line(win.docs[0], 2, "0:01\t0:04\terster")
    tab.tab_shown()
    assert "geändert" in tab.info.text()


def test_rules_dialog(tab, qtbot):
    d = RulesDialog(tab.rules, tab)
    qtbot.addWidget(d)
    row = next(i for i, r in enumerate(d.shown) if r.key == "kobe")
    d.table.item(row, 0).setCheckState(Qt.Unchecked)
    d.table.item(row, 2).setText("nade")
    d.accept()
    r = ap.RuleBook.load()
    assert not r.on("kobe") and r.words("kobe") == ["nade"] and r.words("tempo") == ap.RuleBook().words("tempo")


def test_clock_spin(qtbot):
    s = ClockSpin()
    qtbot.addWidget(s)
    for t in (0, 59.9, 3723.4):
        assert s.valueFromText(s.textFromValue(t)) == t


def test_closing_while_working(tab, win):  # noqa: F811
    tab.build()
    win.close()
    assert not win.hanging_threads() and not tab._previews.exists()


def test_empty(win):  # noqa: F811
    assert not win.autopilot.build() and "Eingabe" in win.autopilot.status.text()
