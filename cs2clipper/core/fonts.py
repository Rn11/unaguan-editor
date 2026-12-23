"""Eigene Schriften für die Untertitel.

Eine Schrift ist immer eine Datei (TTF, OTF, TTC). Beim Hinzufügen wird sie in den
Zustandsordner kopiert (``schriften/``) und beim Einbrennen ffmpeg mitgegeben. So sieht der
Text überall gleich aus, auch wenn die Schrift später deinstalliert oder verschoben wird.

Angesprochen wird sie über den vollen Namen aus der Datei (z. B. „Burbank Big Bold Italic“),
damit bei Schriften mit mehreren Schnitten genau die gewählte Datei genommen wird.
"""
from __future__ import annotations

import os
import shutil
import struct
import sys
from pathlib import Path

from . import state

SUFFIXES = {".ttf", ".otf", ".ttc"}
CUSTOM_DIR = "schriften"
_MAGIC = {b"\x00\x01\x00\x00", b"OTTO", b"true"}


class FontError(RuntimeError):
    """Deutsche Fehlermeldung für die Oberfläche."""


def custom_dir() -> Path:
    return state.state_dir() / CUSTOM_DIR


def _names(path: Path) -> dict[int, str]:
    """Einträge der ``name``-Tabelle (nur Kopf und diese Tabelle werden gelesen)."""
    with open(path, "rb") as f:
        head = f.read(12)
        if head[:4] == b"ttcf":                 # Sammlung: erste Schrift
            f.seek(12)
            f.seek(struct.unpack(">I", f.read(4))[0])
            head = f.read(12)
        if head[:4] not in _MAGIC:
            raise FontError(f"{path.name} ist keine TTF- oder OTF-Schrift.")
        count = struct.unpack(">H", head[4:6])[0]
        table = None
        for _ in range(count):
            tag, _sum, off, length = struct.unpack(">4sIII", f.read(16))
            if tag == b"name":
                table = (off, length)
        if table is None:
            raise FontError(f"{path.name} enthält keinen Schriftnamen.")
        f.seek(table[0])
        data = f.read(table[1])
    _fmt, n, strings = struct.unpack(">HHH", data[:6])
    best: dict[int, tuple[int, str]] = {}
    for i in range(n):
        plat, _enc, lang, nid, length, off = struct.unpack(">6H", data[6 + 12 * i:18 + 12 * i])
        raw = data[strings + off:strings + off + length]
        if plat in (0, 3):
            text, rank = raw.decode("utf-16-be", "ignore"), 3 if plat == 3 and lang == 0x409 else 2
        elif plat == 1:
            text, rank = raw.decode("mac-roman", "ignore"), 1
        else:
            continue
        text = text.replace("\x00", "").strip()
        if text and rank > best.get(nid, (0, ""))[0]:
            best[nid] = (rank, text)
    return {k: v for k, (_r, v) in best.items()}


def font_name(path: str | Path) -> str:
    """Name, unter dem libass genau diese Datei findet (voller Name, sonst PostScript-/Familienname)."""
    path = Path(path)
    try:
        names = _names(path)
    except (OSError, struct.error) as e:
        raise FontError(f"{path.name} kann nicht als Schrift gelesen werden (beschädigt?).") from e
    for nid in (4, 6, 1):
        # Komma trennt in der Untertitel-Datei die Felder, solche Namen gehen dort nicht
        if names.get(nid) and "," not in names[nid]:
            return names[nid]
    raise FontError(f"{path.name} enthält keinen brauchbaren Schriftnamen.")


def scan(folders: list[Path]) -> dict[str, Path]:
    """Alle lesbaren Schriften in den Ordnern: Name -> Datei, alphabetisch."""
    found: dict[str, Path] = {}
    for d in folders:
        if not d.is_dir():
            continue
        for p in sorted(d.rglob("*")):
            if p.suffix.lower() in SUFFIXES:
                try:
                    found.setdefault(font_name(p), p)
                except FontError:
                    continue
    return dict(sorted(found.items(), key=lambda kv: kv[0].lower()))


def custom_fonts() -> dict[str, Path]:
    """Vom Nutzer hinzugefügte Schriften."""
    return scan([custom_dir()])


def system_dirs() -> list[Path]:
    if sys.platform == "win32":
        dirs = [Path(os.environ.get("WINDIR") or r"C:\Windows") / "Fonts"]
        if os.environ.get("LOCALAPPDATA"):      # „Nur für diesen Benutzer“ installiert
            dirs.append(Path(os.environ["LOCALAPPDATA"]) / "Microsoft" / "Windows" / "Fonts")
        return dirs
    if sys.platform == "darwin":
        return [Path("/System/Library/Fonts"), Path("/Library/Fonts"), Path.home() / "Library" / "Fonts"]
    return [Path("/usr/share/fonts"), Path("/usr/local/share/fonts"), Path.home() / ".local" / "share" / "fonts"]


def installed_fonts() -> dict[str, Path]:
    """Auf dem PC installierte Schriften (dauert bei vielen Schriften einen Moment)."""
    return scan(system_dirs())


def add_font(path: str | Path) -> str:
    """Schriftdatei übernehmen, gibt den Namen für :attr:`SubStyle.font` zurück."""
    path = Path(path)
    if path.suffix.lower() not in SUFFIXES:
        raise FontError(f"{path.name}: Nur TTF-, OTF- und TTC-Dateien gehen (WOFF bitte vorher umwandeln).")
    name = font_name(path)
    old = custom_fonts().get(name)
    dest = old or custom_dir() / path.name
    n = 2
    while old is None and dest.exists():        # gleicher Dateiname, andere Schrift
        dest = custom_dir() / f"{path.stem}_{n}{path.suffix}"
        n += 1
    try:
        if dest.resolve() != path.resolve():
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, dest)
    except OSError as e:
        raise FontError(f"Schrift konnte nicht gespeichert werden: {e}") from e
    return name
