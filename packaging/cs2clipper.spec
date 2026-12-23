# PyInstaller-Spec: onedir, Fenster-App. Aufruf aus dem Repo-Wurzelordner:
#   pyinstaller packaging/cs2clipper.spec --noconfirm
# Danach wird ffmpeg/ (ffmpeg, ffprobe, Lizenz) neben die exe kopiert.
import os
import shutil
from pathlib import Path

ROOT = Path(SPECPATH).parent
# Nur der Pakettest setzt einen anderen Startpunkt (tests/paket/start_*.py)
ENTRY = ROOT / os.environ["PAKETTEST_ENTRY"] if os.environ.get("PAKETTEST_ENTRY") else ROOT / "cs2clipper" / "__main__.py"

a = Analysis(
    [str(ENTRY)],
    pathex=[str(ROOT)],
    excludes=["tkinter"],
    # Schriften für die TikTok-Untertitel (SIL OFL)
    datas=[(str(ROOT / "cs2clipper" / "assets" / "fonts"), "cs2clipper/assets/fonts")],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="CS2Clipper",
    console=False,
    upx=False,
)
coll = COLLECT(exe, a.binaries, a.datas, name="CS2Clipper", upx=False)

ff_src = ROOT / "ffmpeg"
if ff_src.is_dir():
    ff_dst = Path(DISTPATH) / "CS2Clipper" / "ffmpeg"
    shutil.rmtree(ff_dst, ignore_errors=True)
    shutil.copytree(ff_src, ff_dst)
else:
    print("WARNUNG: ffmpeg/ fehlt, ffmpeg wird nicht mitgeliefert")
