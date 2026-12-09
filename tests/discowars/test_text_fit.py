"""Lange Namen, halbe Punkte, 3 Personen: kein Text darf einen anderen überdecken."""
from __future__ import annotations

import copy
from pathlib import Path

import pytest
from PIL import Image, ImageDraw

from discowars.model import Person, project_from_csv
from discowars.render import list_styles, render_frame
from discowars.styles.common import ELLIPSIS, fit_text, font, ft

CSV = Path(__file__).parent / "data" / "wertungen.csv"
LONG = ["Kaufland K-Classic Premium", "Gut & Günstig Edeka Spezial", "Lidl Deluxe Feinschmecker",
        "Aldi Süd Gourmet Auswahl", "Rewe Beste Wahl Bio", "Netto Marken-Discount", "Penny Ready Supreme"]
STRIKE_GREY = (170, 170, 165)     # Kreidetafel: durchgestrichene alte Zahl liegt absichtlich halb drüber


def _project(style, long=False, half=False, three=False):
    p = project_from_csv(CSV, style=style)
    ev = []
    for e in p.events:
        e = copy.copy(e)
        if long and e.kind == "aufloesung":
            e.text = LONG[(e.product - 1) % len(LONG)]
        if half and e.kind == "punkte" and e.person == "A" and e.points is not None:
            e.points = min(10, e.points + 0.5)
        ev.append(e)
        if three and e.kind == "punkte" and e.person == "B":
            c = copy.copy(e)
            c.person, c.t = "C", e.t + 0.01
            c.points = min(10, e.points + (2.5 if half else 2))
            ev.append(c)
    p.events = ev
    if three:
        p.persons = [Person("A", "Maximilian"), Person("B", "Konstantin"), Person("C", "Friederike")]
    return p


@pytest.fixture
def text_boxes(monkeypatch):
    rec = []
    orig = ImageDraw.ImageDraw.text

    def text(self, xy, txt, fill=None, font=None, anchor=None, *a, **kw):
        if font is not None and str(txt).strip(" .-=") and fill != STRIKE_GREY and fill != STRIKE_GREY + (255,):
            # LED: Grund- und Hervorhebungsebene liegen übereinander -> nach Bildgröße gruppieren
            key = ("L", self.im.size) if self.mode == "L" else id(self)
            rec.append((key, str(txt), self.textbbox(xy, txt, font=font, anchor=anchor), self))
        return orig(self, xy, txt, fill, font, anchor, *a, **kw)

    monkeypatch.setattr(ImageDraw.ImageDraw, "text", text)
    return rec


def _overlaps(rec, gap=2):
    out = []
    for i, (ka, ta, a, _) in enumerate(rec):
        for kb, tb, b, _ in rec[i + 1:]:
            if ka != kb or ta == tb:        # gleicher Text = Lauftext-Wiederholung
                continue
            if a[0] < b[2] + gap and b[0] < a[2] + gap and a[1] < b[3] + gap and b[1] < a[3] + gap:
                out.append((ta, tb))
    return out


@pytest.mark.parametrize("style", [s for s, _ in list_styles()])
@pytest.mark.parametrize("case", [dict(long=True, half=True, three=True), dict(long=True, half=True)],
                         ids=["lang_halb_3", "lang_halb_2"])
def test_keine_ueberlappung(style, case, text_boxes):
    render_frame(_project(style, **case), 420.0)
    assert text_boxes, "nichts gezeichnet?"
    assert _overlaps(text_boxes) == []


def _draw():
    return ImageDraw.Draw(Image.new("RGBA", (10, 10)))


def test_fit_text_passt_unveraendert():
    f, txt = fit_text(_draw(), "Aldi", font, 30, 200)
    assert txt == "Aldi" and f is font(30)


def test_fit_text_verkleinert_dann_kuerzt():
    d = _draw()
    full = d.textlength("Kaufland Premium", font=font(30))
    f, txt = fit_text(d, "Kaufland Premium", font, 30, full * 0.85)
    assert txt == "Kaufland Premium" and f.size < 30 and d.textlength(txt, font=f) <= full * 0.85
    f, txt = fit_text(d, "Kaufland K-Classic Premium", "Bungee-Regular.ttf", 30, 150)
    assert txt.endswith(ELLIPSIS) and f.size == 21 and d.textlength(txt, font=f) <= 150
    assert f.getname() == ft("Bungee-Regular.ttf", 21).getname()


def test_fit_text_zahlen_werden_nie_gekuerzt():
    d = _draw()
    f, txt = fit_text(d, "17,5", font, 34, 20, ellipsis=False)
    assert txt == "17,5" and d.textlength(txt, font=f) <= 20
