"""Mehrere Clips am Stück untertiteln (läuft im CutWorker, ohne Oberfläche)."""
from __future__ import annotations

import threading

from cs2clipper.core import subtitles, tiktok, whisper
from cs2clipper.core.compress import CompressError, video_props
from cs2clipper.core.cutting import _ffprobe_for
from cs2clipper.core.tools import ToolNotFound, require_tool

from .tiktok_editor import load_job_words, words_file


def _covers(covered: tuple[float, float] | None, duration: float) -> bool:
    return covered is not None and covered[0] <= 0.25 and covered[1] >= duration - 0.25


def needs_speech(job) -> bool:
    """Muss für diesen Clip (noch) Sprache erkannt werden?"""
    words, covered = load_job_words(job)
    return not words or not _covers(covered, job.duration)


def run(job, settings: tiktok.TikTokSettings, model: str, lang: str, encoder: str = "auto",
        cancel: threading.Event | None = None) -> tuple[str, str]:
    """Ein Clip: Sprache erkennen (nur was fehlt), Untertitel speichern, Video schreiben.
    ("neu"|"ohne Sprache"|"fehler"|"abgebrochen", Text). Wirft nie."""
    try:
        if not job.source.exists():
            return "fehler", f"Video {job.source.name} nicht mehr vorhanden (verschoben oder gelöscht?)"
        ff = require_tool("ffmpeg")
        out = tiktok.output_for(job.output, settings.fmt)
        words, covered = load_job_words(job)
        if not words or not _covers(covered, job.duration):
            streams = video_props(job.source, _ffprobe_for(ff)).audio_streams
            if streams == 0:
                return "ohne Sprache", "Das Video hat keine Tonspur."
            new = whisper.transcribe(job.source, start=job.start, duration=job.duration, language=lang, key=model,
                                     audio_streams=streams, ffmpeg=ff, cancel=cancel)
            words = subtitles.merge_new(words, covered, new) if words and covered else new
            if not words:
                return "ohne Sprache", "Keine Sprache erkannt, kein Video erzeugt."
            subtitles.save_words(words_file(out), words, job.start, job.duration)
        job.find_zooms(ff, cancel)
        r = tiktok.export(job.source, out, words, settings, start=job.start, duration=job.duration, ffmpeg=ff,
                          encoder=encoder, cancel=cancel, zooms=job.zooms)
        if r.ok:
            return "neu", f"{r.output}  ({r.note})"
        return ("abgebrochen" if r.error == "abgebrochen" else "fehler"), r.error
    except whisper.Cancelled:
        return "abgebrochen", "abgebrochen"
    except (whisper.WhisperError, CompressError, ToolNotFound) as e:
        return "fehler", str(e)
    except Exception as e:  # noqa: BLE001 - der nächste Clip soll trotzdem laufen
        return "fehler", f"Unerwarteter Fehler: {e}"
