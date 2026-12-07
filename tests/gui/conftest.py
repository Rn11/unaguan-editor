import os
import shutil
import subprocess
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

NOTES = """*cs2_001:\tschon in Vegas
0:01\t0:03\terster
cs2_002:\t[Notiz]
0:02\t0:04~\tlustig
[0:05\t0:07]\tvielleicht
[0:09 0:06]\tverdreht
cs2:003:
0:01\t0:02\tdrei
cs2_lang:
1:00:00\t1:00:10\tzu lang fürs Video
nix lol
"""


@pytest.fixture(scope="session")
def ffmpeg_ok():
    if not (shutil.which("ffmpeg") and shutil.which("ffprobe")):
        pytest.skip("ffmpeg/ffprobe nicht installiert")
    return True


def make_video(path: Path, seconds: int = 12) -> Path:
    """Kleines Testvideo mit zwei Tonspuren (wie OBS: Spiel + Discord)."""
    subprocess.run([
        "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
        "-f", "lavfi", "-i", f"testsrc=size=160x90:rate=10:duration={seconds}",
        "-f", "lavfi", "-i", f"sine=frequency=440:duration={seconds}",
        "-f", "lavfi", "-i", f"sine=frequency=880:duration={seconds}",
        "-map", "0:v", "-map", "1:a", "-map", "2:a",
        "-c:v", "libx264", "-preset", "ultrafast", "-g", "10", "-c:a", "aac",
        "-metadata:s:a:0", "title=Spiel", "-metadata:s:a:1", "title=Discord",
        str(path)], check=True)
    return path


@pytest.fixture(scope="session")
def video_dir(tmp_path_factory, ffmpeg_ok):
    d = tmp_path_factory.mktemp("videos")
    for name in ("cs2_001", "cs2_002", "cs2_003", "aufnahme_unbekannt"):
        make_video(d / f"{name}.mkv")
    return d


@pytest.fixture
def notes_file(tmp_path):
    p = tmp_path / "CS2_-_Timestamps.txt"
    p.write_text(NOTES, encoding="utf-8")
    return p


@pytest.fixture(autouse=True)
def _no_modal_dialogs(monkeypatch):
    """Ein unerwarteter modaler Dialog würde den Testlauf (v. a. unter Windows) endlos blockieren.

    Stattdessen schlägt der Test mit dem Dialogtext fehl. Tests, die einen Dialog erwarten,
    patchen ihn selbst (das überschreibt dieses Fixture).
    """
    from PySide6.QtWidgets import QInputDialog, QMessageBox

    def fail(kind):
        def _f(*a, **k):
            texts = [str(x) for x in a[1:3]]
            raise AssertionError(f"Unerwarteter Dialog ({kind}): " + " | ".join(texts))
        return _f

    for name in ("critical", "warning", "information", "question"):
        monkeypatch.setattr(QMessageBox, name, fail(name))
    monkeypatch.setattr(QInputDialog, "getText", fail("getText"))
