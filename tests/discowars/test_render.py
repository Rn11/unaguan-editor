from pathlib import Path

import pytest
from PIL import ImageChops

from discowars import render as R
from discowars.model import Event, Person, project_from_csv
from discowars.styles.common import fonts_dir

DATA = Path(__file__).parent / "data" / "wertungen.csv"
STYLE_IDS = ["karte", "balken", "show", "sport", "saeulen", "kassenbon", "regaletikett", "led", "kreidetafel",
             "popart"]


@pytest.fixture
def proj():
    return project_from_csv(DATA)


def same(a, b):
    return ImageChops.difference(a, b).getbbox() is None


def test_list_styles():
    ids = [s for s, _ in R.list_styles()]
    assert sorted(ids) == sorted(STYLE_IDS)
    assert all(name for _, name in R.list_styles())


@pytest.mark.parametrize("sid", STYLE_IDS)
def test_every_style_renders(proj, sid):
    proj.style = sid
    img = R.render_frame(proj, 420.0)
    assert img.mode == "RGBA" and img.size == (1920, 1080)
    tab = R.render_layer(proj, 420.0, "tabelle")
    assert tab.getbbox() is not None
    # Personen generisch: drei Personen gehen auch
    proj.persons.append(Person("C", "Max"))
    proj.events.append(Event(300, "punkte", 2, "C", 7.5))
    assert R.render_layer(proj, 420.0, "tabelle").getbbox() is not None


@pytest.mark.parametrize("sid", STYLE_IDS)
def test_schema(sid):
    sch = R.style_options_schema(sid)
    keys = [o["key"] for o in sch]
    for k in ("skala", "tabelle_x", "tabelle_y", "akzent"):
        assert k in keys
    for o in sch:
        assert set(o) >= {"key", "label", "type", "default"}
        assert o["type"] in ("float", "int", "color", "text")


def test_empty_before_start_and_layers(proj):
    assert R.render_frame(proj, -1.0).getbbox() is None
    img = R.render_frame(proj, 10.0, layers=["produktleiste"])
    box = img.getbbox()
    assert box and box[1] >= 1000          # nur unten
    proj.layers = {"tabelle": False, "jetzt_im_test": False, "produktleiste": False}
    assert R.render_frame(proj, 420.0).getbbox() is None


def test_options_scale_position_accent(proj):
    proj.style = "karte"
    base = R.render_layer(proj, 420.0, "tabelle").getbbox()
    proj.style_options = {"skala": 0.5, "unbekannt": 123}
    small = R.render_layer(proj, 420.0, "tabelle").getbbox()
    assert (small[2] - small[0]) < (base[2] - base[0]) * 0.6
    assert abs(small[2] - base[2]) <= 14          # rechts verankert (Ebene hat 20 px Rand)
    proj.style_options = {"tabelle_x": 100, "tabelle_y": 200}
    moved = R.render_layer(proj, 420.0, "tabelle").getbbox()
    assert abs(moved[0] - 100) <= 25 and abs(moved[1] - 200) <= 25
    proj.style_options = {"akzent": "#00FF00"}
    img = R.render_layer(proj, 300.0, "produktleiste")      # aktuelles Produkt in Akzentfarbe
    assert (0, 255, 0, 235) in [c for _, c in img.getcolors(1 << 20)]


def test_product_count_in_bar(proj):
    a = R.render_layer(proj, 10.0, "produktleiste").getbbox()
    proj.product_count = 9
    b = R.render_layer(proj, 10.0, "produktleiste").getbbox()
    assert (b[2] - b[0]) > (a[2] - a[0]) + 300


def test_static_key_semantics(proj):
    for ly in R.LAYERS:
        assert R.static_key(proj, -5.0, ly) == R.static_key(proj, -1.0, ly)   # leer
    # ruhige Strecke (Tabelle Nr. 7 steht) -> gleicher Schlüssel, gleiches Bild
    k1, k2 = R.static_key(proj, 312.0, "tabelle"), R.static_key(proj, 316.0, "tabelle")
    assert k1 == k2
    assert same(R.render_layer(proj, 312.0, "tabelle"), R.render_layer(proj, 316.0, "tabelle"))
    # Animation (Auflösung) -> eindeutige Schlüssel
    assert R.static_key(proj, 348.6, "tabelle") != R.static_key(proj, 348.7, "tabelle")
    # andere Projektdaten -> anderer Schlüssel
    proj.title = "anders"
    assert R.static_key(proj, 312.0, "tabelle") != k1


@pytest.mark.parametrize("ly", R.LAYERS)
def test_static_key_never_lies(proj, ly):
    """Gleicher Schlüssel bei benachbarten Bildern => gleiches Bild (auch knapp an Animationsgrenzen)."""
    fps = proj.fps
    ts = [338.45 + 0.9 + 2 / fps, 342.6 + 0.45, 348.49 + 0.62, 271.3 + 0.52, 30.92 + 0.6 + 0.36, 350.23 + 0.61]
    for t in ts:
        t2 = t + 3 / fps
        if R.static_key(proj, t, ly) == R.static_key(proj, t2, ly):
            assert same(R.render_layer(proj, t, ly), R.render_layer(proj, t2, ly)), (ly, t)


def test_continuous_style_has_unique_keys(proj):
    proj.style = "led"
    assert R.static_key(proj, 312.0, "tabelle") != R.static_key(proj, 316.0, "tabelle")


def test_fonts_bundled():
    d = fonts_dir()
    for f in ("Oswald.ttf", "CaveatBrush-Regular.ttf", "Anton-Regular.ttf", "OFL.txt"):
        assert (d / f).is_file()


def test_cli_render(tmp_path, proj):
    from discowars.cli import main
    out = tmp_path / "a.png"
    assert main(["render", str(DATA), "--frame", "345", str(out)]) == 0
    from PIL import Image
    assert Image.open(out).size == (1920, 1080)
    js = tmp_path / "p.punkte.json"
    assert main(["csv2json", str(DATA), str(js), "--personen", "A=Sven,B=Lars"]) == 0
    assert main(["stile"]) == 0
