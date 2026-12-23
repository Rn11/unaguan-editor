"""Importliste für VEGAS Pro (``Datei > Importieren > EDL-Textdatei (*.txt)``).

VEGAS liest ein eigenes, semikolongetrenntes Textformat ("VEGAS EDL"): eine Kopfzeile
mit Feldnamen und je Ereignis eine Zeile. Zeiten sind Millisekunden. Video liegt in
Spur 1, Ton in Spur 0 – so wie VEGAS selbst solche Dateien schreibt.

Zwei Varianten:

* ``clips``: verweist auf die geschnittenen Clipdateien, hintereinander auf der Zeitleiste.
* ``original``: verweist direkt auf die Originalaufnahme mit Start/Länge je Clip
  (inkl. Puffer). Dafür muss nichts geschnitten werden, und VEGAS schneidet framegenau.

Die Clips werden in zeitlicher Reihenfolge (wie in der Notiz) hintereinander gelegt,
optional mit einer Lücke dazwischen.
"""
from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

from .cutting import CutJob
from .fsutil import discard, replace_retry
from .notes import describe_os_error

FIELDS = ["ID", "Track", "StartTime", "Length", "PlayRate", "Locked", "Normalized", "StretchMethod",
          "Looped", "OnRuler", "MediaType", "FileName", "Stream", "StreamStart", "StreamLength",
          "FadeTimeIn", "FadeTimeOut", "SustainGain", "CurveIn", "GainIn", "CurveOut", "GainOut",
          "Layer", "Color", "CurveInR", "CurveOutR", "PlayPitch", "LockPitch", "FirstChannel", "Channels"]

TRACK_AUDIO = 0
TRACK_VIDEO = 1


@dataclass
class VegasEvent:
    path: Path          # Mediendatei
    stream_start: float  # Sekunden in der Datei
    length: float       # Sekunden
    label: str = ""


def events_from_jobs(jobs: Iterable[CutJob], mode: str = "clips") -> list[VegasEvent]:
    """Ereignisse aus Schnittaufträgen, sortiert nach Video und Startzeit.

    ``mode="clips"``: die Clipdatei ab ``job.preroll`` (kopierte Clips beginnen am Keyframe vor
    dem Start, dieser Vorlauf wird übersprungen; ab dem nächsten Keyframe kopierte Clips sind
    kürzer); ``mode="original"``: das Quellvideo ab ``job.start``.
    """
    if mode not in ("clips", "original"):
        raise ValueError(f"unbekannter Modus: {mode}")
    out = []
    for j in sorted(jobs, key=lambda j: (str(j.source).lower(), j.start, j.clip.line)):
        if mode == "clips":
            # preroll > 0: Clip beginnt früher (Vorlauf überspringen); < 0: beginnt später
            # (ab nächstem Keyframe kopiert), das Ereignis ist dann entsprechend kürzer
            pre = getattr(j, "preroll", 0.0) or 0.0
            out.append(VegasEvent(j.output, max(0.0, pre), max(0.1, j.duration + min(0.0, pre)), j.output.stem))
        else:
            out.append(VegasEvent(j.source, j.start, j.duration, j.output.stem))
    return out


def _ms(sec: float) -> str:
    return f"{sec * 1000:.4f}"


def _row(eid: int, track: int, start: float, ev: VegasEvent, media: str) -> list[str]:
    return [str(eid), str(track), _ms(start), _ms(ev.length), "1.000000", "FALSE", "FALSE", "0",
            "FALSE", "FALSE", media, f'"{ev.path}"', "0", _ms(ev.stream_start), _ms(ev.length),
            "0.0000", "0.0000", "1.000000", "4", "0.000000", "4", "0.000000", "0", "-1", "4", "4",
            "0.000000", "FALSE", "0", "0"]


def edl_text(events: list[VegasEvent], gap: float = 0.0, audio: bool = True) -> str:
    """Inhalt der VEGAS-EDL. ``gap`` = Sekunden Abstand zwischen den Clips auf der Zeitleiste."""
    lines = [";".join(f'"{f}"' for f in FIELDS)]
    starts, t = [], 0.0
    for ev in events:
        starts.append(t)
        t += ev.length + gap
    eid = 1
    for ev, st in zip(events, starts):
        lines.append("; ".join(_row(eid, TRACK_VIDEO, st, ev, "VIDEO")))
        eid += 1
    if audio:
        for ev, st in zip(events, starts):
            lines.append("; ".join(_row(eid, TRACK_AUDIO, st, ev, "AUDIO")))
            eid += 1
    return "\r\n".join(lines) + "\r\n"


def write_edl(events: list[VegasEvent], path: str | Path, gap: float = 0.0, audio: bool = True) -> Path:
    """Schreibt die EDL. Windows-Zeichensatz, damit VEGAS Pfade mit Umlauten liest;
    nur wenn das nicht geht (z. B. Emoji im Pfad), UTF-8 mit BOM."""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    text = edl_text(events, gap, audio)
    try:
        data = text.encode("cp1252")
    except UnicodeEncodeError:
        data = text.encode("utf-8-sig")
    tmp = p.with_name(p.name + ".teil")
    try:
        tmp.write_bytes(data)
        replace_retry(tmp, p)
    except OSError:         # voll oder gesperrt: die alte Liste bleibt ganz
        discard(tmp)
        raise
    return p


def write_group_edls(jobs: Iterable[CutJob], mode: str = "clips", gap: float = 0.0,
                     only_existing: bool = True, ffprobe: str | Path | None = None) -> list[Path]:
    """Eine EDL je Video, neben die Clips: ``<clips>/<Video>/<Video>_vegas[_original].txt``.

    Im Modus ``clips`` kommen nur Clipdateien hinein, die es wirklich gibt (``only_existing``).
    Mit ``ffprobe`` wird bei Jobs ohne bekannten Vorlauf (``preroll == 0``, z. B. neu geplant)
    an der Clipdatei gemessen, wie viel früher oder später sie beginnt.
    „Vielleicht“-Clips kommen in eine zweite Liste ``…_mit_vielleicht.txt``.
    Ist eine Liste gesperrt, werden die übrigen trotzdem geschrieben, danach kommt der Fehler.
    """
    by_folder: dict[Path, list[CutJob]] = {}
    for j in jobs:
        folder = j.folder or j.output.parent
        by_folder.setdefault(folder, []).append(j)
    written: list[Path] = []
    failed: list[str] = []

    def write(js: list[CutJob], path: Path) -> None:
        try:
            written.append(write_edl(events_from_jobs(js, mode), path, gap))
        except OSError as e:
            failed.append(describe_os_error(e, path))

    suffix = "_vegas" if mode == "clips" else "_vegas_original"
    for folder, js in by_folder.items():
        if mode == "clips" and only_existing:
            js = [j for j in (_with_existing_output(j) for j in js) if j is not None]
            if ffprobe is not None:
                js = [_with_offset(j, ffprobe) for j in js]
        if not js:
            continue
        sure = [j for j in js if not j.clip.optional]
        base = folder / f"{folder.name}{suffix}"
        if sure:
            write(sure, base.with_name(base.name + ".txt"))
        if len(sure) != len(js):
            write(js, base.with_name(base.name + "_mit_vielleicht.txt"))
    if failed:
        raise OSError("\n".join(failed) + (f"\n{len(written)} andere Liste(n) wurden geschrieben." if written else ""))
    return written


def _with_existing_output(job: CutJob) -> CutJob | None:
    """Job mit der tatsächlich geschriebenen Clipdatei (die Endung kann beim Schneiden
    wechseln, z. B. .mp4 -> .mkv). ``None``, wenn es keine gibt."""
    if job.output.exists():
        return job
    for ext in (".mkv", ".mp4", ".mov"):
        alt = job.output.with_suffix(ext)
        if alt.exists():
            from dataclasses import replace
            return replace(job, output=alt)
    return None


def measure_offsets(jobs: Iterable[CutJob], ffprobe: str | Path, cancel: threading.Event | None = None) -> None:
    """Versatz aller vorhandenen Clipdateien messen und merken (:func:`cutting.clip_offset`).
    Dauert bei vielen Clips, darum für den Hintergrund und mit mehreren ffprobe nebeneinander."""
    def one(job: CutJob) -> None:
        if cancel is not None and cancel.is_set():
            return
        have = _with_existing_output(job)
        if have is not None:
            _with_offset(have, ffprobe)
    with ThreadPoolExecutor(max_workers=4, thread_name_prefix="vegas") as pool:
        list(pool.map(one, jobs))


def _with_offset(job: CutJob, ffprobe: str | Path) -> CutJob:
    if getattr(job, "preroll", 0.0):
        return job
    from dataclasses import replace

    from .cutting import clip_offset
    return replace(job, preroll=clip_offset(job, ffprobe))
