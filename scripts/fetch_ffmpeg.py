"""Lädt eine feste ffmpeg-Version für Windows, prüft die SHA-256-Summe und
legt ffmpeg.exe, ffprobe.exe und die Lizenz in ``ffmpeg/`` ab.

Aufruf: python scripts/fetch_ffmpeg.py [Zielordner]   (Standard: ./ffmpeg)
"""
from __future__ import annotations

import hashlib
import sys
import tempfile
import urllib.request
import zipfile
from pathlib import Path

FFMPEG_VERSION = "7.1.1"
URL = (
    "https://github.com/GyanD/codexffmpeg/releases/download/"
    f"{FFMPEG_VERSION}/ffmpeg-{FFMPEG_VERSION}-essentials_build.zip"
)
SHA256 = "04861d3339c5ebe38b56c19a15cf2c0cc97f5de4fa8910e4d47e5e6404e4a2d4"
WANTED = {"bin/ffmpeg.exe": "ffmpeg.exe", "bin/ffprobe.exe": "ffprobe.exe",
          "LICENSE": "FFMPEG-LICENSE.txt"}


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main() -> int:
    dest = Path(sys.argv[1] if len(sys.argv) > 1 else "ffmpeg").resolve()
    dest.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        zpath = Path(tmp) / "ffmpeg.zip"
        print(f"Lade {URL}")
        urllib.request.urlretrieve(URL, zpath)
        digest = sha256(zpath)
        if digest != SHA256:
            print(f"Checksumme falsch: {digest} (erwartet {SHA256})", file=sys.stderr)
            return 1
        with zipfile.ZipFile(zpath) as zf:
            prefix = f"ffmpeg-{FFMPEG_VERSION}-essentials_build/"
            for member, target in WANTED.items():
                (dest / target).write_bytes(zf.read(prefix + member))
    (dest / "FFMPEG-VERSION.txt").write_text(
        f"ffmpeg {FFMPEG_VERSION} essentials (gyan.dev)\n{URL}\nsha256 {SHA256}\n",
        encoding="utf-8",
    )
    print(f"ffmpeg {FFMPEG_VERSION} in {dest}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
