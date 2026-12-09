"""Selbsttest der gebauten App: ``DiscoWars.exe --selftest`` schreibt selftest.log neben die exe.

Prüft Schriften, Rendering aller Stile, Overlay-Paket (kurzer Ausschnitt) und ffmpeg.
Exit-Code 0 = alles in Ordnung.
"""
from __future__ import annotations

import sys
import tempfile
import traceback
from pathlib import Path


def _log_path() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent / "selftest.log"
    return Path.cwd() / "selftest.log"


def run() -> int:
    lines: list[str] = []
    ok = True

    def step(name, fn):
        nonlocal ok
        try:
            res = fn()
            lines.append(f"OK    {name}" + (f": {res}" if res else ""))
        except Exception:  # noqa: BLE001
            ok = False
            lines.append(f"FEHLER {name}\n{traceback.format_exc()}")

    from . import __version__
    lines.append(f"DiscoWars Overlay-Editor {__version__}, Python {sys.version.split()[0]}")
    from .model import Event, Person, Project
    from . import render, package, tools

    pr = Project(persons=[Person("A", "Sven"), Person("B", "Lars")], product_count=3, events=[
        Event(0.0, "test", product=1), Event(2.0, "punkte", 1, "A", 7), Event(2.5, "punkte", 1, "B", 6),
        Event(4.0, "test", product=2), Event(5.0, "punkte", 2, "A", 5), Event(5.5, "punkte", 2, "B", 8),
        Event(7.0, "ende"), Event(8.0, "aufloesung", 1, text="Aldi"), Event(9.0, "aufloesung", 2, text="Lidl"),
    ])

    def styles():
        ids = [s for s, _ in render.list_styles()]
        for s in ids:
            pr.style = s
            im = render.render_frame(pr, 6.0)
            assert im.size == (1920, 1080) and im.getbbox(), s
        pr.style = "kreidetafel"
        return f"{len(ids)} Stile"

    step("Stile rendern", styles)

    def paket():
        with tempfile.TemporaryDirectory() as d:
            package.export_package(pr, d, start=0.0, end=10.0)
            n = len(list(Path(d).rglob("*.png")))
            assert (Path(d) / "platzierung.csv").is_file() and n > 0
            return f"{n} PNG"

    step("Overlay-Paket", paket)
    step("ffmpeg", lambda: str(tools.require_tool("ffmpeg")))
    step("ffprobe", lambda: str(tools.require_tool("ffprobe")))

    def gui():
        from PySide6 import QtWidgets  # noqa: F401
        return "PySide6 importierbar"

    step("Oberfläche", gui)
    lines.append("ERGEBNIS: " + ("OK" if ok else "FEHLER"))
    try:
        _log_path().write_text("\n".join(lines) + "\n", encoding="utf-8")
    except OSError:
        pass
    print("\n".join(lines))
    return 0 if ok else 1
