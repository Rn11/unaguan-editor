"""Gibt die Release-Notiz für eine Version aus.

Aufruf: python scripts/release_notes.py <version> [vorheriger_tag]

Nimmt den Abschnitt ``## <version>`` aus CHANGELOG.md. Fehlt er, wird eine
Liste der Commit-Titel seit dem vorherigen Tag erzeugt. Unten wird immer ein
Download-Hinweis angehängt.
"""
from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

FOOTER = """
---
**Download:** `CS2Clipper-Setup-{v}.exe` herunterladen und ausführen (installiert nach C:\\Program Files, fragt nach Adminrechten).
Alternativ `CS2Clipper-{v}-win64.zip` entpacken und `CS2Clipper.exe` starten. ffmpeg ist enthalten.
"""


def changelog_section(version: str, text: str) -> str | None:
    m = re.search(rf"^## {re.escape(version)}\s*$(.*?)(?=^## |\Z)", text, re.M | re.S)
    return m.group(1).strip() if m else None


def versions(text: str) -> list[str]:
    return re.findall(r"^## (\d[\w.\-]*)\s*$", text, re.M)


def from_commits(prev_tag: str | None) -> str:
    rng = f"{prev_tag}..HEAD" if prev_tag else "HEAD"
    out = subprocess.run(["git", "log", "--no-merges", "--pretty=- %s", rng],
                         capture_output=True, text=True, cwd=ROOT).stdout.strip()
    return "Änderungen:\n\n" + (out or "- Kleinere Verbesserungen")


def notes(version: str, prev_tag: str | None = None) -> str:
    cl = ROOT / "CHANGELOG.md"
    text = cl.read_text(encoding="utf-8") if cl.exists() else ""
    body = changelog_section(version, text) or from_commits(prev_tag)
    return body + "\n" + FOOTER.format(v=version)


if __name__ == "__main__":
    if len(sys.argv) >= 2 and sys.argv[1] == "--list":
        print("\n".join(versions((ROOT / "CHANGELOG.md").read_text(encoding="utf-8"))))
    else:
        print(notes(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else None))
