"""Externe Programme (ffmpeg, ffprobe) finden und aufrufen."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

#: Umgebungsvariable, die einen Ordner mit ffmpeg/ffprobe vorgibt (für Tests/Entwicklung).
ENV_TOOL_DIR = "CS2CLIPPER_TOOL_DIR"


class ToolNotFound(RuntimeError):
    """ffmpeg/ffprobe wurde weder neben der App noch im PATH gefunden."""


def _exe(name: str) -> str:
    if sys.platform == "win32" and not name.lower().endswith(".exe"):
        return name + ".exe"
    return name


def _search_dirs() -> list[Path]:
    dirs: list[Path] = []
    env = os.environ.get(ENV_TOOL_DIR)
    if env:
        dirs.append(Path(env))
    meipass = getattr(sys, "_MEIPASS", None)  # PyInstaller
    if meipass:
        dirs += [Path(meipass), Path(meipass) / "bin", Path(meipass) / "ffmpeg"]
    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
        dirs += [exe_dir, exe_dir / "bin", exe_dir / "ffmpeg"]
    # Entwicklungsmodus: <repo>/bin
    repo = Path(__file__).resolve().parents[2]
    dirs.append(repo / "bin")
    return dirs


def find_tool(name: str) -> Path | None:
    """Sucht ein Programm (z.B. ``"ffmpeg"``).

    Reihenfolge: Ordner aus ``CS2CLIPPER_TOOL_DIR``, PyInstaller-``_MEIPASS``
    (und ``bin/``), Ordner der exe (und ``bin/``), ``<repo>/bin``, danach PATH.
    """
    exe = _exe(name)
    for d in _search_dirs():
        p = d / exe
        if p.is_file():
            return p
    w = shutil.which(name)
    return Path(w) if w else None


def require_tool(name: str) -> Path:
    p = find_tool(name)
    if p is None:
        raise ToolNotFound(f"{name} wurde nicht gefunden. Es sollte neben der App im Ordner 'bin' liegen.")
    return p


def subprocess_kwargs() -> dict:
    """Unter Windows kein Konsolenfenster für ffmpeg aufpoppen lassen."""
    if sys.platform == "win32":
        return {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)}
    return {}


def probe_duration(path: str | Path, ffprobe: str | Path | None = None) -> float | None:
    """Länge eines Videos in Sekunden per ffprobe, ``None`` wenn nicht lesbar."""
    info = probe(path, ffprobe)
    return info.duration if info else None


class ProbeInfo:
    """Kurzinfo zu einer Videodatei."""

    def __init__(self, duration: float | None, audio_streams: int, video_codec: str | None):
        self.duration = duration
        self.audio_streams = audio_streams
        self.video_codec = video_codec

    def __repr__(self) -> str:
        return f"ProbeInfo(duration={self.duration}, audio_streams={self.audio_streams}, video_codec={self.video_codec!r})"


def probe(path: str | Path, ffprobe: str | Path | None = None) -> ProbeInfo | None:
    fp = str(ffprobe or require_tool("ffprobe"))
    cmd = [fp, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=60, **subprocess_kwargs())
    except (OSError, subprocess.TimeoutExpired):
        return None
    if r.returncode != 0:
        return None
    try:
        data = json.loads(r.stdout or "{}")
    except json.JSONDecodeError:
        return None
    dur = None
    try:
        dur = float(data.get("format", {}).get("duration"))
    except (TypeError, ValueError):
        pass
    streams = data.get("streams", [])
    if dur is None:
        for s in streams:
            try:
                dur = max(dur or 0.0, float(s.get("duration")))
            except (TypeError, ValueError):
                pass
    audio = sum(1 for s in streams if s.get("codec_type") == "audio")
    vcodec = next((s.get("codec_name") for s in streams if s.get("codec_type") == "video"), None)
    return ProbeInfo(dur, audio, vcodec)
