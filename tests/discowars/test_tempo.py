"""Zwischenspeicher und Abkürzungen für mehr Tempo dürfen am Ergebnis nichts ändern."""
from pathlib import Path

import pytest
from PIL import Image, ImageDraw

from discowars import package as PK
from discowars import render as R
from discowars.model import Event, project_from_csv
from discowars.styles import common as C
from discowars.styles import retro

DATA = Path(__file__).parent / "data" / "wertungen.csv"
STYLE_IDS = [s for s, _ in R.list_styles()]


def _clear():
    for c in (C._length, C._mask, retro._led_leer, retro._tafel_leer):
        c.cache_clear()
    C._rotated.clear()
    retro._bon_schatten_cache.clear()


@pytest.mark.parametrize("sid", STYLE_IDS)
def test_animation_same_with_and_without_caches(sid):
    proj = project_from_csv(DATA)
    proj.style = sid
    # Einblenden, Punkte mit Platztausch, Auflösung: jeweils mehrere Bilder nacheinander
    ts = [a + i / 15 for a in (348.49, 271.3) for i in range(7)] + [R.state(proj).tl.fenster[0][0] - 0.2]
    warm = [R.render_layer(proj, t, "tabelle").tobytes() for t in ts]
    for t, w in zip(ts, warm):
        _clear()
        assert R.render_layer(proj, t, "tabelle").tobytes() == w, t


@pytest.mark.parametrize("angle", [1.2, -2.2, 0, 90, 180.0, 14.5])
def test_rotate_like_last(angle):
    key = f"test{angle}"
    img = Image.new("RGBA", (300, 220), (20, 60, 90, 200))
    for box in ([10, 10, 60, 40], [250, 180, 299, 219], [0, 0, 299, 219], [120, 90, 121, 91]):
        img = img.copy()
        ImageDraw.Draw(img).rectangle(box, fill=(255, box[0], 0, 255 - box[1]))
        want = img.rotate(angle, resample=Image.BICUBIC, expand=True)
        assert C.rotate_like_last(key, img, angle).tobytes() == want.tobytes()
        assert C.rotate_like_last(key, img, angle).tobytes() == want.tobytes()
    C._rotated.pop(key, None)


def _full(img):
    return img.quantize(256, method=Image.Quantize.FASTOCTREE, dither=Image.Dither.NONE).convert("RGBA").tobytes()


@pytest.mark.parametrize("sid", STYLE_IDS)
def test_quantize_same_as_whole_image(sid):
    proj = project_from_csv(DATA)
    proj.style = sid
    for t in (348.6, 420.0):
        for ly in R.LAYERS:
            img = R.render_layer(proj, t, ly)
            box = img.getbbox()
            if box:
                assert PK._quantize(img, box).convert("RGBA").tobytes() == _full(img), (t, ly)


@pytest.mark.parametrize("box", [(0, 0, 400, 300), (0, 0, 60, 300), (0, 0, 400, 20), (399, 299, 400, 300),
                                 (150, 100, 250, 200), (0, 0, 1, 1)])
def test_quantize_edges_and_soft_shadow(box):
    img = Image.new("RGBA", (400, 300), (0, 0, 0, 0))
    w, h = box[2] - box[0], box[3] - box[1]
    part = Image.new("RGBA", (w, h))
    part.putdata([((x * 7) % 256, (y * 5) % 256, 90, 255) if (x + y) % 3 else (0, 0, 0, 1 + (x * y) % 31)
                  for y in range(h) for x in range(w)])
    img.paste(part, box[:2])
    assert PK._quantize(img, img.getbbox()).convert("RGBA").tobytes() == _full(img)


def test_history_values_are_not_shared():
    """Aufrufer dürfen den Verlauf verändern, ohne den gemerkten Stand zu beschädigen."""
    proj = project_from_csv(DATA)
    proj.events += [Event(1.0, "punkte", 1, "A", 3), Event(2.0, "punkte", 1, "A", 4)]
    tl = R.state(proj).tl
    assert tl.verlauf(1, "A", 2.5) == [3, 4]
    tl.verlauf(1, "A", 2.5).clear()
    assert tl.verlauf(1, "A", 2.5) == [3, 4] and tl.verlauf(1, "A", 1.5) == [3]
