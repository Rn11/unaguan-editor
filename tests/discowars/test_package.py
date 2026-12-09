import subprocess
from pathlib import Path

import pytest
from PIL import Image

from discowars.tools import find_tool
from discowars.model import project_from_csv
from discowars.package import Cancelled, export_package, export_preview_video, tc

DATA = Path(__file__).parent / "data" / "wertungen.csv"


@pytest.fixture
def proj():
    p = project_from_csv(DATA)
    p.title = "Testfolge Eistee"
    return p


def test_tc():
    assert tc(340.75) == "05m40_75s"
    assert tc(0) == "00m00_00s"


def test_package_short_range(tmp_path, proj):
    calls = []
    out = export_package(proj, tmp_path / "paket", progress=lambda d, t, s: calls.append((d, t, s)),
                         start=336.0, end=344.0)
    lines = (out / "platzierung.csv").read_text(encoding="utf-8").splitlines()
    assert lines[0] == "# fps=59.940060"
    assert lines[1] == "ebene;start_s;dauer_s;typ;datei;bilder"
    rows = [ln.split(";") for ln in lines[2:]]
    assert rows
    layers = [r[0] for r in rows]
    assert layers == sorted(layers, key=["produktleiste", "jetzt_im_test", "tabelle"].index)
    assert set(layers) == {"produktleiste", "jetzt_im_test", "tabelle"}
    for ebene, start, dauer, typ, datei, bilder in rows:
        assert 336.0 <= float(start) < 344.0 and float(dauer) > 0
        f = out / datei
        assert f.is_file(), datei
        assert Path(datei).name.startswith(tc(float(start)))
        if typ == "sequenz":
            assert len(list(f.parent.glob("*.png"))) == int(bilder)
        else:
            assert typ == "bild" and bilder == "1"
        im = Image.open(f)
        assert im.size == (1920, 1080)
    # Standbilder sind auf 256 Farben mit Alpha reduziert
    still = next(out / r[4] for r in rows if r[3] == "bild")
    assert Image.open(still).mode == "P"
    # Korrektur bei 338.45 -> Tabellen-Animation als Sequenz, danach Standbild
    tab = [r for r in rows if r[0] == "tabelle"]
    assert tab[0][3] == "sequenz" and abs(float(tab[0][1]) - 338.655) < 0.01
    assert any(r[3] == "bild" for r in tab)
    assert (out / "Overlays_einfuegen.cs").read_text(encoding="utf-8").startswith("// VEGAS Pro Skript")
    anl = (out / "ANLEITUNG.txt").read_text(encoding="utf-8")
    assert "Testfolge Eistee" in anl and "Kreidetafel" in anl and "1-7" in anl
    assert calls and calls[-1][0] == calls[-1][1]


def test_package_cancel(tmp_path, proj):
    with pytest.raises(Cancelled):
        export_package(proj, tmp_path / "p", cancel=lambda: True, start=300, end=302)


@pytest.mark.skipif(find_tool("ffmpeg") is None or find_tool("ffprobe") is None, reason="ffmpeg fehlt")
def test_preview_video(tmp_path, proj):
    out = export_preview_video(proj, tmp_path / "v.mp4", start=310.0, end=311.0)
    r = subprocess.run([str(find_tool("ffprobe")), "-v", "error", "-select_streams", "v:0", "-show_entries",
                        "stream=codec_name,width,height", "-of", "csv=p=0", str(out)],
                       capture_output=True, text=True, check=True)
    assert r.stdout.strip() == "h264,1920,1080"
    with pytest.raises(Cancelled):
        export_preview_video(proj, tmp_path / "w.mp4", start=310.0, end=311.0, cancel=lambda: True)
    assert not (tmp_path / "w.mp4").exists()
