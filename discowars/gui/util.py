"""Hilfsfunktionen der GUI: Zeitformat, Typnamen, Zustandsordner, Bildumwandlung."""
from __future__ import annotations

import json
import os
import re
import sys
import tempfile
from pathlib import Path

from PySide6.QtGui import QImage

from ..model import write_json

KIND_NAMES = {
    "test": "Jetzt im Test",
    "punkte": "Punkte",
    "ende": "Ende Verkostung",
    "aufloesung": "Auflösung",
    "tabelle": "Endstand",
}
KIND_COLORS = {
    "test": "#3DA5FF",
    "punkte": "#FF7A1A",
    "ende": "#C062FF",
    "aufloesung": "#FFC43D",
    "tabelle": "#4CD07D",
}
VIDEO_EXTS = (".mp4", ".mov", ".mkv", ".avi", ".m4v", ".webm", ".mts", ".m2ts", ".wmv")
TRANSCRIPT_EXTS = (".srt", ".vtt", ".txt")
FALLBACK_BRANDS = ["Aldi", "Lidl", "Kaufland", "Netto", "Penny", "Rewe", "Edeka", "Norma", "Marke"]


def known_brands() -> list[str]:
    try:
        from ..transcript import KNOWN_BRANDS
        names = list(KNOWN_BRANDS)
        return names or list(FALLBACK_BRANDS)
    except Exception:  # noqa: BLE001
        return list(FALLBACK_BRANDS)


def fmt_time(t: float | None, cc: bool = True) -> str:
    """Sekunden -> ``m:ss,cc`` (bzw. ``m:ss``)."""
    if t is None:
        return ""
    t = max(0.0, float(t))
    cs = int(round(t * 100))
    m, rest = divmod(cs, 6000)
    s, c = divmod(rest, 100)
    return f"{m}:{s:02d},{c:02d}" if cc else f"{m}:{s:02d}"


_TIME_RE = re.compile(r"^\s*(?:(\d+):)?(?:(\d+):)?(\d+(?:[.,]\d*)?)\s*s?\s*$")


def parse_time(text: str) -> float:
    """``"5:40,75"``, ``"1:05:40"``, ``"340.75"``, ``"340,75"`` -> Sekunden. Fehler -> ValueError."""
    s = (text or "").strip()
    m = _TIME_RE.match(s)
    if not m:
        raise ValueError(f"Ungültige Zeit „{text}“ (Format m:ss,cc oder Sekunden)")
    a, b, c = m.groups()
    sec = float(c.replace(",", "."))
    if a is not None and b is not None:
        return int(a) * 3600 + int(b) * 60 + sec
    if a is not None:
        return int(a) * 60 + sec
    return sec


def state_dir() -> Path:
    """Ordner für Autosave und „Zuletzt geöffnet“ (Env ``DISCOWARS_STATE_DIR`` überschreibt)."""
    env = os.environ.get("DISCOWARS_STATE_DIR")
    if env:
        p = Path(env)
    elif sys.platform == "win32":
        p = Path(os.environ.get("APPDATA") or Path.home()) / "DiscoWars"
    elif sys.platform == "darwin":
        p = Path.home() / "Library" / "Application Support" / "DiscoWars"
    else:
        p = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "DiscoWars"
    try:
        p.mkdir(parents=True, exist_ok=True)
    except OSError:                  # Profil nicht erreichbar (Netzlaufwerk weg, Rechte): trotzdem starten
        p = Path(tempfile.gettempdir()) / "DiscoWars"
        p.mkdir(parents=True, exist_ok=True)
    return p


def presets_dir() -> Path:
    """Benutzer-Vorlagenordner (``<Zustandsordner>/vorlagen``)."""
    p = state_dir() / "vorlagen"
    p.mkdir(parents=True, exist_ok=True)
    return p


def load_recent() -> list[str]:
    try:
        data = json.loads((state_dir() / "zuletzt.json").read_text(encoding="utf-8"))
        return [str(x) for x in data if isinstance(x, str)][:10]
    except Exception:  # noqa: BLE001
        return []


def save_recent(paths: list[str]) -> None:
    try:
        write_json(state_dir() / "zuletzt.json", paths[:10], indent=1)
    except OSError:
        pass


def pil_to_qimage(img) -> QImage:
    if img.mode != "RGBA":
        img = img.convert("RGBA")
    data = img.tobytes("raw", "RGBA")
    q = QImage(data, img.width, img.height, img.width * 4, QImage.Format.Format_RGBA8888)
    # vormultipliziert: Format, das QPainter ohne Umrechnung je Bild zeichnet; legt zugleich eine Kopie an
    return q.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)


def is_project_json(path: str) -> bool:
    """True, wenn die JSON-Datei ein Projekt ist (sonst z. B. Whisper-Transkript)."""
    if str(path).lower().endswith(".punkte.json"):
        return True
    try:
        with open(path, "rb") as f:
            raw = f.read(8192)
    except OSError:
        return False
    # auch UTF-16 (Windows-Editor „Unicode“); ein am Blockende zerschnittenes Zeichen stört nicht
    utf16 = raw[:2] in (b"\xff\xfe", b"\xfe\xff")
    head = raw.decode("utf-16" if utf16 else "utf-8-sig", errors="replace")
    head = head.lstrip()
    return head.startswith("{") and ('"discowars-punkte"' in head or '"events"' in head or '"persons"' in head)


def friendly_error(exc: BaseException) -> str:
    """Fehlermeldung für Nicht-Programmierer (deutsch, ohne Python-Fachbegriffe)."""
    name = getattr(exc, "filename", None)
    where = f"\n„{name}“" if name else ""
    if isinstance(exc, PermissionError):
        return ("Keine Berechtigung, dort zu schreiben oder zu lesen." + where
                + "\nBitte einen anderen Ordner wählen (z. B. unter Dokumente) oder die Datei schließen, "
                  "falls sie gerade in einem anderen Programm geöffnet ist.")
    if isinstance(exc, FileNotFoundError):
        return "Datei oder Ordner nicht gefunden." + where
    if isinstance(exc, FileExistsError):
        return "Dort liegt schon eine Datei mit diesem Namen (statt eines Ordners)." + where
    if isinstance(exc, (NotADirectoryError, IsADirectoryError)):
        return "Der Pfad ist ungültig (Ordner und Datei verwechselt?)." + where
    if isinstance(exc, OSError) and getattr(exc, "errno", None) == 28:
        return "Der Datenträger ist voll." + where
    if isinstance(exc, OSError):
        return f"Datei-Fehler: {exc.strerror or exc}{where}"
    if isinstance(exc, MemoryError):
        return "Nicht genug Arbeitsspeicher. Bitte andere Programme schließen und es erneut versuchen."
    return str(exc) or type(exc).__name__
