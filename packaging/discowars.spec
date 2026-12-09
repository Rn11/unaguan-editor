# PyInstaller-Spec für den DiscoWars Overlay-Editor (Schwester-Tool, unabhängig von CS2 Clipper).
#   pyinstaller packaging/discowars.spec --noconfirm
# Ergebnis: dist/DiscoWars/DiscoWars.exe (+ ffmpeg/ falls im Repo-Wurzelordner vorhanden).
import shutil
from pathlib import Path

ROOT = Path(SPECPATH).parent
PKG = ROOT / "discowars"

datas = [(str(p), "discowars/fonts") for p in sorted((PKG / "fonts").iterdir()) if p.is_file()]
datas += [(str(PKG / "Overlays_einfuegen.cs"), "discowars")]

a = Analysis(
    [str(ROOT / "packaging" / "discowars_launcher.py")],
    pathex=[str(ROOT)],
    datas=datas,
    hiddenimports=["discowars.gui.app", "discowars.cli", "discowars.selftest"],
    excludes=["tkinter", "cs2clipper"],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="DiscoWars", console=False, upx=False)
coll = COLLECT(exe, a.binaries, a.datas, name="DiscoWars", upx=False)

ff_src = ROOT / "ffmpeg"
if ff_src.is_dir():
    ff_dst = Path(DISTPATH) / "DiscoWars" / "ffmpeg"
    shutil.rmtree(ff_dst, ignore_errors=True)
    shutil.copytree(ff_src, ff_dst)
else:
    print("WARNUNG: ffmpeg/ fehlt, ffmpeg wird nicht mitgeliefert")
