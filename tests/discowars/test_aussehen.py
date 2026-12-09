"""Anpassbares Aussehen: Farbrollen, Größen, Farbschemata, Beispiel-Vorschau."""
import pytest

from discowars import presets as PR
from discowars import render as R
from discowars import styles as ST
from discowars.model import Project
from discowars.sample import sample_project


def _frame(style, opts=None):
    """Beispielbild + Bild kurz nach dem Aufdecken von Produkt 1 (Aufleuchten in der Leiste)."""
    p = Project()
    p.style = style
    p.style_options = dict(opts or {})
    sp, t = sample_project(p)
    flip = next(e.t for e in sp.events if e.kind == "aufloesung")
    return R.render_frame(sp, t).tobytes() + R.render_frame(sp, flip + 0.1).tobytes()


STYLES = [sid for sid, _ in R.list_styles()]


@pytest.mark.parametrize("style", STYLES)
def test_explicit_defaults_render_identically(style):
    """Alle Standardwerte ausdrücklich gesetzt = gleiches Bild wie ohne Optionen."""
    defaults = {o["key"]: o["default"] for o in R.style_options_schema(style)}
    assert _frame(style, defaults) == _frame(style)


@pytest.mark.parametrize("style", STYLES)
def test_every_color_role_has_a_visible_effect(style):
    base = _frame(style)
    for o in R.style_options_schema(style):
        if o["type"] != "color":
            continue
        assert o.get("group") == "farbe" and o["label"]
        sig = "#00FF00" if o["default"].upper() == "#FF00FF" else "#FF00FF"
        assert _frame(style, {o["key"]: sig}) != base, f"{style}: Farbe {o['key']} wirkt nicht"


@pytest.mark.parametrize("key,val", [("deckkraft", 50), ("badge_skala", 1.5), ("leiste_skala", 0.7)])
def test_size_and_opacity_options(key, val):
    assert _frame("karte", {key: val}) != _frame("karte")


@pytest.mark.parametrize("bad", ["abc", None, "", float("nan"), -5, 99999, True, [1, 2]])
def test_broken_values_do_not_crash(bad):
    opts = {k: bad for k in ("deckkraft", "badge_skala", "leiste_skala", "hintergrund", "schrift", "tafel",
                             "zeile1", "tabelle_hg")}
    for style in STYLES:
        _frame(style, opts)


def test_schemes_set_only_known_colors():
    names = [n for n, _ in ST.schemes()]
    assert len(names) == len(set(names)) >= 4
    for style in STYLES:
        keys = {o["key"] for o in R.style_options_schema(style)}
        for _name, colors in ST.schemes():
            opts = ST.scheme_options(style, colors)
            assert set(opts) <= keys
            _frame(style, opts)
    assert "tabelle_hg" in ST.scheme_options("show", dict(ST.SCHEMES[1][1]))
    assert "tabelle_hg" not in ST.scheme_options("kassenbon", dict(ST.SCHEMES[1][1]))


def test_option_groups_are_known():
    gids = {g for g, _ in ST.GROUPS}
    for style in STYLES:
        for o in R.style_options_schema(style):
            assert o.get("group") in gids, o


def test_sample_project_shows_all_layers_and_keeps_original():
    p = Project()
    p.style = "karte"
    p.style_options = {"akzent": "#123456"}
    sp, t = sample_project(p)
    assert p.events == [] and sp is not p
    sp.style_options["akzent"] = "#FFFFFF"
    assert p.style_options["akzent"] == "#123456"
    st = R.state(sp)
    assert st.tl.sichtbar(t) == 1
    for ly in R.LAYERS:
        assert R.render_layer(sp, t, ly).getbbox() is not None, ly


def test_preset_roundtrip_keeps_colors(tmp_path):
    p = Project()
    p.style = "kreidetafel"
    p.style_options = {"tafel": "#203040", "kreide_p1": "#ABCDEF", "badge_skala": 1.3}
    f = PR.save_preset(p, tmp_path / "x.vorlage.json")
    q = PR.apply_preset(Project(), PR.load_preset(f))
    assert q.style_options == p.style_options
    assert _frame("kreidetafel", q.style_options) == _frame("kreidetafel", p.style_options)
