"""Selbsttest für die gebaute App (``CS2Clipper.exe --selftest``).

Prüft, ob ffmpeg und ffprobe gefunden werden und laufen, schreibt das
Ergebnis nach stdout (falls vorhanden) und in ``selftest.log`` neben der exe,
weil die Fenster-exe keine Konsole hat. Rückgabe: 0 = ok, 1 = Fehler.

Suchreihenfolge wie in der GUI: Umgebungsvariable CS2CLIPPER_FFMPEG_DIR,
Ordner ``ffmpeg/`` neben der exe (bzw. im Repo-Wurzelordner), dann PATH.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path


def app_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def find_tool(name: str, base: Path | None = None) -> Path | None:
    exe = name + (".exe" if os.name == "nt" else "")
    dirs = []
    if os.environ.get("CS2CLIPPER_FFMPEG_DIR"):
        dirs.append(Path(os.environ["CS2CLIPPER_FFMPEG_DIR"]))
    dirs.append((base or app_dir()) / "ffmpeg")
    for d in dirs:
        if (d / exe).is_file():
            return d / exe
    found = shutil.which(name)
    return Path(found) if found else None


def tool_version(path: Path) -> str:
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    out = subprocess.run(
        [str(path), "-version"], capture_output=True, text=True,
        timeout=30, creationflags=flags, check=True,
    ).stdout
    return out.splitlines()[0] if out else ""


def selftest(base: Path | None = None) -> int:
    base = base or app_dir()
    lines, ok = [], True
    for name in ("ffmpeg", "ffprobe"):
        path = find_tool(name, base)
        if path is None:
            lines.append(f"FEHLT {name}")
            ok = False
            continue
        try:
            lines.append(f"OK {name}: {path} | {tool_version(path)}")
        except Exception as exc:  # noqa: BLE001
            lines.append(f"FEHLER {name}: {path} | {exc}")
            ok = False
    # Schriften für die TikTok-Untertitel müssen mitgeliefert sein
    fonts = sorted((Path(__file__).resolve().parent / "assets" / "fonts").glob("*.ttf"))
    if len(fonts) >= 8:
        lines.append(f"OK Schriften: {len(fonts)}")
    else:
        lines.append(f"FEHLT Schriften für Untertitel (nur {len(fonts)} gefunden)")
        ok = False
    ff = find_tool("ffmpeg", base)
    if ff is not None:
        try:
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            out = subprocess.run([str(ff), "-hide_banner", "-filters"], capture_output=True, text=True,
                                 timeout=30, creationflags=flags).stdout
            lines.append(("OK" if " ass " in out else "HINWEIS kein") + " ffmpeg-Filter ass (Untertitel)")
        except Exception as exc:  # noqa: BLE001
            lines.append(f"HINWEIS ffmpeg -filters: {exc}")
    lines.append("SELFTEST " + ("OK" if ok else "FEHLGESCHLAGEN"))
    text = "\n".join(lines)
    if sys.stdout is not None:
        print(text)
    try:
        (base / "selftest.log").write_text(text + "\n", encoding="utf-8")
    except OSError:
        pass
    return 0 if ok else 1
