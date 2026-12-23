"""Baut den Text der Discord-Release-Nachricht.

Aufruf: python scripts/discord_message.py <changelog> <version> <titel> <download-url> <release-url>

Die Nachricht erklärt, was neu oder geändert ist (aus dem Abschnitt ``## <version>``
der CHANGELOG-Datei) und, wo der Changelog es sagt, kurz wie es geht. Discord
erlaubt höchstens 2000 Zeichen: Ist der Abschnitt zu lang, wird jeder Punkt auf
seinen ersten Satz gekürzt (der beschreibt, was es ist und meist schon, wo man es
findet), und reicht das nicht, fallen hintere Punkte weg. Der Rest steht dann in
den Release Notes, auf die die Nachricht verlinkt.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

MORE = "\n… und mehr, siehe Release Notes."
LIMIT = 1900  # Discord: 2000, Rest für die Erwähnung davor und als Puffer


def section(version: str, text: str) -> str | None:
    m = re.search(rf"^## {re.escape(version)}\s*$(.*?)(?=^## |\Z)", text, re.M | re.S)
    return m.group(1).strip() if m else None


def blocks(body: str) -> list[str]:
    """Fügt umbrochene Zeilen zusammen: ein Eintrag pro Aufzählungspunkt/Absatz/Überschrift."""
    out: list[str] = []
    for line in body.splitlines():
        s = line.strip()
        if not s:
            out.append("")
        elif s.startswith(("- ", "* ", "#")) or not out or out[-1] == "":
            # „**…“ am Zeilenanfang ist nur nach einer Leerzeile eine Überschrift, sonst Fortsetzung
            out.append(s)
        else:
            out[-1] += " " + s
    # mehrere Leerzeilen zusammenfassen
    res: list[str] = []
    for b in out:
        if b == "" and (not res or res[-1] == ""):
            continue
        res.append(b)
    while res and res[-1] == "":
        res.pop()
    return res


_SENTENCE = re.compile(r"(?<=[.!?“\"])\s+(?=[A-ZÄÖÜ„\"])")
# Abkürzungen mit Punkt beenden keinen Satz („z. B.“, „d. h.“, „ca.“ …)
_ABBREV = {"z.", "b.", "d.", "h.", "u.", "a.", "bzw.", "ca.", "evtl.", "ggf.", "inkl.", "usw.", "vgl.", "bspw.",
           "(z.", "max.", "min.", "nr."}


def first_sentence(item: str) -> str:
    prefix = ""
    if item.startswith(("- ", "* ")):
        prefix, item = item[:2], item[2:]
    # Sätze innerhalb von `code` nicht trennen: Positionen außerhalb von Backticks suchen
    for m in _SENTENCE.finditer(item):
        before = item[: m.start()]
        last_word = before.rsplit(None, 1)[-1].lower() if before.split() else ""
        if last_word in _ABBREV:
            continue
        if before.count("`") % 2 == 0:
            short = item[: m.start()]
            return prefix + short
    return prefix + item


def render(lines: list[str]) -> str:
    return "\n".join(lines).strip()


def build(changelog: str, version: str, title: str, download: str, release: str) -> str:
    body = section(version, changelog) or "Kleinere Verbesserungen."
    head = f"**{title} {version} ist da!**"
    foot = (f"\n\n**Download:** {download}\n"
            f"Alle Dateien und ausführliche Release Notes: <{release}>")
    budget = LIMIT - len(head) - len(foot) - 4
    bl = blocks(body)
    text = render(bl)
    if len(text) > budget:
        bl = [first_sentence(b) if b.startswith(("- ", "* ")) else b for b in bl]
        text = render(bl)
    cut = len(text) > budget
    # Beim Kürzen kommt der Hinweis MORE dazu, der muss auch noch hineinpassen
    while cut and bl and len(text) > budget - len(MORE):
        bl.pop()
        text = render(bl)
    if cut:
        # verwaiste Überschrift am Ende entfernen
        while bl and (bl[-1] == "" or (bl[-1].startswith("**") and bl[-1].endswith("**"))):
            bl.pop()
        text = render(bl) + MORE
    return f"{head}\n\n{text}{foot}"


if __name__ == "__main__":
    cl, ver, title, dl, rel = sys.argv[1:6]
    print(build(Path(cl).read_text(encoding="utf-8"), ver, title, dl, rel))
