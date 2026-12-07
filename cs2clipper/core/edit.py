"""Clips in der Notizdatei ändern: Zeiten verschieben, sichten (ja/nein), neue Clips eintragen.

Alle Funktionen ändern nichts selbst, sondern liefern :class:`~cs2clipper.core.notes.Fix`
(eine Zeile ersetzen) bzw. neue Zeilen. Angewendet wird mit ``apply_fixes`` und
gespeichert mit ``save_lines_with_backup`` – wie bei den Korrekturvorschlägen.

Das Format der Zeile bleibt erhalten: Trennzeichen, Tabs, ``~``, ``[ ]``, ``*``
und Kommentar werden nicht angefasst, nur die geänderte Zeit wird ersetzt.

Sichten der „Vielleicht“-Clips ``[ ]``:

* **Ja** entfernt die eckigen Klammern: ``[12:30  12:55]  text`` → ``12:30  12:55  text``.
* **Nein** setzt ein ``x`` davor: ``x[12:30  12:55]  text``. Der Clip bleibt lesbar in
  der Datei, wird aber nie geschnitten (``Clip.rejected``). ``x`` wieder löschen macht
  das rückgängig.
"""
from __future__ import annotations

import re

from .notes import PREFIX_RE, TIME_RE, Clip, Fix, NotesDoc, VideoGroup, fmt


def _time_spans(line: str) -> list[tuple[int, int]]:
    """Positionen (ohne ``~``) von Start- und Endzeit einer Clipzeile."""
    out = []
    for m in TIME_RE.finditer(line):
        end = m.end(3) if m.group(3) is not None else m.end(2)
        out.append((m.start(1), end))
        if len(out) == 2:
            break
    return out


def format_like(old: str, sec: float) -> str:
    """Zeit im Stil der alten Angabe (``h:mm:ss`` falls schon vorher, ``.`` als Trenner falls vorher)."""
    sec = max(0, int(round(sec)))
    hours = old.count(":") + old.count(".") == 2 or sec >= 3600
    new = fmt(sec, force_hours=hours)
    if "." in old and ":" not in old:
        new = new.replace(":", ".")
    return new


def clip_times_fix(doc: NotesDoc, clip: Clip, start: float | None = None, end: float | None = None) -> Fix | None:
    """Fix, der Start und/oder Ende eines Clips auf neue Sekunden setzt. ``None``, wenn sich nichts ändert."""
    line = doc.lines[clip.line - 1]
    spans = _time_spans(line)
    if len(spans) < 2:
        return None
    new = line
    parts = []
    # von hinten ersetzen, damit die vordere Position gültig bleibt
    for label, val, span, old_sec in (("Ende", end, spans[1], clip.end), ("Start", start, spans[0], clip.start)):
        if val is None or int(round(val)) == old_sec:
            continue
        old_txt = line[span[0]:span[1]]
        txt = format_like(old_txt, val)
        new = new[:span[0]] + txt + new[span[1]:]
        parts.insert(0, f"{label} {old_txt} → {txt}")
    if new == line:
        return None
    return Fix(clip.line, line, new, ", ".join(parts))


def keep_fix(doc: NotesDoc, clip: Clip) -> Fix | None:
    """„Ja“ beim Sichten: eckige Klammern entfernen (und ein evtl. ``x`` davor)."""
    line = doc.lines[clip.line - 1]
    m = PREFIX_RE.match(line)
    if not m or not (m.group(3) or m.group(2)):
        return None
    new = line
    spans = _time_spans(line)
    if m.group(3):
        # schließende Klammer: erste "]" hinter der Endzeit
        after = spans[1][1] if len(spans) == 2 else m.end()
        close = line.find("]", after)
        if close >= 0:
            new = new[:close] + new[close + 1:]
        new = new[:m.start(3)] + new[m.end(3):]
    if m.group(2):
        new = new[:m.start(2)] + new[m.end(2):]
    return Fix(clip.line, line, new, f"Clip {clip.nr} behalten")


def reject_fix(doc: NotesDoc, clip: Clip) -> Fix | None:
    """„Nein“ beim Sichten: ``x`` direkt vor die Klammer/Zeit setzen. Nichts, wenn schon aussortiert."""
    line = doc.lines[clip.line - 1]
    m = PREFIX_RE.match(line)
    if not m or m.group(2):
        return None
    pos = m.start(3) if m.group(3) else m.end()
    if m.group(1):  # "*" bleibt vorn
        pos = max(pos, m.end(1))
    new = line[:pos] + "x" + line[pos:]
    return Fix(clip.line, line, new, f"Clip {clip.nr} aussortiert")


def unreject_fix(doc: NotesDoc, clip: Clip) -> Fix | None:
    """Aussortieren rückgängig: nur das ``x`` entfernen, Klammern bleiben."""
    line = doc.lines[clip.line - 1]
    m = PREFIX_RE.match(line)
    if not m or not m.group(2):
        return None
    return Fix(clip.line, line, line[:m.start(2)] + line[m.end(2):], f"Clip {clip.nr} wieder aufgenommen")


def _group_end_line(doc: NotesDoc, group: VideoGroup) -> int:
    """Letzte Zeile (1-basiert) des Abschnitts einer Gruppe, ohne Leerzeilen am Ende."""
    idx = next(i for i, g in enumerate(doc.groups) if g is group)
    nxt = doc.groups[idx + 1].line if idx + 1 < len(doc.groups) else len(doc.lines) + 1
    last = nxt - 1
    while last > group.line and not doc.lines[last - 1].strip():
        last -= 1
    return last


def _separator(doc: NotesDoc, group: VideoGroup) -> str:
    """Trennzeichen wie in den vorhandenen Clipzeilen (Tab oder Leerzeichen)."""
    for c in group.clips:
        line = doc.lines[c.line - 1]
        spans = _time_spans(line)
        if len(spans) == 2:
            m = re.match(r"~?(\s+)", line[spans[0][1]:])
            if m:
                return "\t" if "\t" in m.group(1) else m.group(1)
    return "\t"


def insert_clip(doc: NotesDoc, group: VideoGroup, start: float, end: float, comment: str = "",
                optional: bool = False) -> tuple[list[str], int]:
    """Neue Clipzeile im Abschnitt der Gruppe einfügen, zeitlich passend einsortiert.

    Liefert (neue Zeilen, Zeilennummer der neuen Zeile, 1-basiert). ``group`` muss zu ``doc`` gehören.
    """
    if group not in doc.groups:
        raise ValueError("Gruppe gehört nicht zu diesen Notizen")
    start, end = sorted((int(round(start)), int(round(end))))
    if end == start:
        end = start + 1
    hours = end >= 3600  # beide Zeiten im selben Stil
    sep = _separator(doc, group)
    t0, t1 = fmt(start, hours), fmt(end, hours)
    text = (f"[{t0}{sep}{t1}]" if optional else f"{t0}{sep}{t1}") + (f"{sep}{comment.strip()}" if comment.strip() else "")
    # nach dem letzten Clip mit Start <= neuem Start, sonst vor dem ersten Clip
    before = [c for c in group.clips if c.start <= start]
    if before:
        at = max(c.line for c in before) + 1
    elif group.clips:
        at = min(c.line for c in group.clips)
    else:
        at = _group_end_line(doc, group) + 1
    lines = list(doc.lines)
    lines.insert(at - 1, text)
    return lines, at


def clip_at_line(doc: NotesDoc, line: int) -> tuple[VideoGroup, Clip] | None:
    for g in doc.groups:
        for c in g.clips:
            if c.line == line:
                return g, c
    return None


