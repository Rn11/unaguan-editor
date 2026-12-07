"""Listen exportieren: Übersichts-CSV (Excel), LosslessCut-CSVs, probleme.txt."""
from __future__ import annotations

import csv
from pathlib import Path
from typing import Iterable

from .notes import NotesDoc, VideoGroup, fmt


def write_overview_csv(groups: Iterable[VideoGroup], path: str | Path) -> None:
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(["Video", "Nr", "Start", "Ende", "Dauer", "Vielleicht", "Ungefähr",
                    "Evtl. erst ab", "Evtl. nur bis", "Kommentar", "Warnung", "Zeile in Notizen", "Stern"])
        for g in groups:
            for c in g.clips:
                appr = "/".join(x for x, y in (("Start", c.start_appr), ("Ende", c.end_appr)) if y)
                w.writerow([g.display_name, c.nr, fmt(c.start), fmt(c.end), fmt(max(0, c.duration)),
                            "ja" if c.optional else "", appr,
                            " / ".join(fmt(t) for t in c.alt_start), " / ".join(fmt(t) for t in c.alt_end),
                            c.comment, c.warn, c.line, "ja" if g.star else ""])


def write_losslesscut_csv(group: VideoGroup, path: str | Path) -> None:
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        for c in group.clips:
            label = ("[vielleicht] " if c.optional else "") + (c.comment or f"Clip {c.nr}")
            w.writerow([c.start, c.end, label])


def write_problems(doc: NotesDoc, path: str | Path) -> None:
    lines = [str(i) for i in doc.issues]
    Path(path).write_text("\n".join(lines) + "\n" if lines else "Keine Probleme gefunden.\n", encoding="utf-8")


def write_all(doc: NotesDoc, outdir: str | Path) -> Path:
    """Schreibt alle Listen nach ``outdir`` und gibt den Ordner zurück."""
    out = Path(outdir)
    out.mkdir(parents=True, exist_ok=True)
    write_overview_csv(doc.groups, out / "clips_uebersicht.csv")
    lc = out / "losslesscut"
    lc.mkdir(exist_ok=True)
    from .cutting import safe_folder
    for g in doc.groups:
        if g.clips and g.name:
            write_losslesscut_csv(g, lc / f"{safe_folder(g.name)}.csv")
    write_problems(doc, out / "probleme.txt")
    return out
