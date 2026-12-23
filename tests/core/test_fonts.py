"""Eigene Schriften: Name lesen, übernehmen, im Bild benutzen."""
import shutil

import pytest

from cs2clipper.core import fonts, tiktok


@pytest.mark.parametrize("name", list(tiktok.FONTS))
def test_reads_names_of_bundled_fonts(name):
    names = fonts.scan([tiktok.FONTS_DIR])
    assert any(n.startswith(name) for n in names)


def test_add_font_copies_and_is_idempotent(tmp_path):
    src = tmp_path / "x" / "Meine.ttf"
    src.parent.mkdir()
    shutil.copy(tiktok.FONTS_DIR / "Bangers-Regular.ttf", src)
    name = fonts.add_font(src)
    assert fonts.add_font(src) == name and len(list(fonts.custom_dir().iterdir())) == 1
    src.unlink()                                    # Original darf verschwinden
    assert fonts.custom_fonts()[name].exists()
    shutil.copy(tiktok.FONTS_DIR / "Anton-Regular.ttf", src)    # gleicher Dateiname, andere Schrift
    other = fonts.add_font(src)
    assert other != name and set(fonts.custom_fonts()) == {name, other}


def test_broken_and_wrong_files_give_german_errors(tmp_path):
    for fname, data in (("a.ttf", b""), ("b.ttf", b"kein font, nur text"), ("d.otf", b"OTTO\x00\x10" + b"\x00" * 30),
                        ("c.woff2", b"wOF2")):
        p = tmp_path / fname
        p.write_bytes(data)
        with pytest.raises(fonts.FontError):
            fonts.add_font(p)
    assert fonts.scan([tmp_path, tmp_path / "fehlt"]) == {}
